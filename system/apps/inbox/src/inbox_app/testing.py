import errno
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final

from pydantic import Field

from imbue.imbue_common.mutable_model import MutableModel
from inbox_app.store import FileToWrite
from inbox_app.store import replace_file_synced
from inbox_app.store import sync_directory
from inbox_app.store import write_files_then_sync_directories
from inbox_app.values import AgentMessage

T0: Final[datetime] = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)


def make_agent_message(
    notification_id: str,
    chat_id: str = "chat-1",
    title: str = "Build finished",
    message: str = "The release build passed.",
    destination: Mapping[str, str] | None = None,
    sent_at: datetime = T0,
    is_watched: bool = False,
) -> AgentMessage:
    """An agent message as the add route would read it, with plain defaults a test overrides."""
    return AgentMessage(
        notification_id=notification_id,
        chat_id=chat_id,
        title=title,
        message=message,
        destination=destination,
        sent_at=sent_at,
        is_watched=is_watched,
    )


class RecordingFileWriter(MutableModel):
    """Writes through the store's own batch writer, records each file replaced and each directory synced, and can
    fail one file's write, as a directory made read-only partway through a call would."""

    written_paths: list[Path] = Field(default_factory=list, description="Every file replaced, in order")
    synced_directories: list[Path] = Field(default_factory=list, description="Every directory synced, in order")
    batches: list[tuple[Path, ...]] = Field(
        default_factory=list, description="The paths of each call of the writer, in order"
    )
    writes_before_failure: int | None = Field(
        default=None, description="When set, this many more files are written, then the next write fails, once"
    )

    def write_files(self, files: Sequence[FileToWrite]) -> None:
        self.batches.append(tuple(file.path for file in files))
        write_files_then_sync_directories(files, self._replace_file, self._sync_directory)

    def _replace_file(self, path: Path, text: str) -> None:
        if self.writes_before_failure == 0:
            self.writes_before_failure = None
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        if self.writes_before_failure is not None:
            self.writes_before_failure = self.writes_before_failure - 1
        replace_file_synced(path, text)
        self.written_paths.append(path)

    def _sync_directory(self, directory: Path) -> None:
        sync_directory(directory)
        self.synced_directories.append(directory)


class MovableClock(MutableModel):
    """A clock a test moves; ``now`` is what the store is given as its clock."""

    current: datetime = Field(description="What now answers")
    next_call_hooks: list[Callable[[], None]] = Field(
        default_factory=list, description="Run one per call of now, first first, before it answers"
    )

    def now(self) -> datetime:
        if self.next_call_hooks:
            self.next_call_hooks.pop(0)()
        return self.current

    def move_to(self, time: datetime) -> None:
        self.current = time

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta
