"""Windows shown for attention: per client, the windows an app's or agent's ``show`` put on screen that the person
has not touched since, in ``attention_windows.json`` (desktop contracts.md section 4.4a).

A window ``show`` raised, repointed, or opened for an app or an agent holds something put there for the person to
see. Until a click or a key press in that window after the show, nobody has seen it: the screen can be on with nobody
at it (a sleeping laptop's brief wakes keep the shell's socket connected). The ``show`` rule never repoints such a
window, so a second show cannot replace what the first one put up unseen (contracts.md section 8).
"""

from collections.abc import Set as AbstractSet
from datetime import datetime
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import AwareDatetime
from pydantic import Field
from pydantic import ValidationError
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import WindowId

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import read_json_object
from imbue.system_interface.shell.state_files import write_json_atomic

ATTENTION_WINDOWS_FILENAME: Final[str] = "attention_windows.json"
ATTENTION_WINDOWS_FILE_VERSION: Final[int] = 1


class AttentionWindowsDocument(FrozenModel):
    """The whole of ``attention_windows.json``."""

    version: int = Field(description="The file format version")
    clients: dict[str, dict[str, AwareDatetime]] = Field(
        description="By client id, by window id: when a show put something in the window for the person to see"
    )


class AttentionWindowStore(MutableModel):
    """Reads and writes ``attention_windows.json`` under the shell's state lock."""

    state_directory: Path = Field(frozen=True, description="The shell's state directory")

    def _path(self) -> Path:
        return self.state_directory / ATTENTION_WINDOWS_FILENAME

    def _read_unlocked(self) -> dict[str, dict[str, datetime]]:
        raw = read_json_object(self._path())
        if raw is None:
            return {}
        try:
            document = AttentionWindowsDocument.model_validate(raw)
        except ValidationError as e:
            logger.warning(
                "Ignored an unreadable attention windows file at {}: {}", self._path(), e.errors()[0]["msg"]
            )
            return {}
        if document.version != ATTENTION_WINDOWS_FILE_VERSION:
            logger.warning("Ignored an attention windows file of version {!r} at {}", document.version, self._path())
            return {}
        return {client_id: dict(shown_at_by_window) for client_id, shown_at_by_window in document.clients.items()}

    def _write_unlocked(self, clients: dict[str, dict[str, datetime]]) -> None:
        kept = {client_id: by_window for client_id, by_window in clients.items() if by_window}
        write_json_atomic(
            self._path(),
            AttentionWindowsDocument(version=ATTENTION_WINDOWS_FILE_VERSION, clients=kept).model_dump(mode="json"),
        )

    def unattended_window_ids(self, client_id: ClientId) -> frozenset[WindowId]:
        """The client's windows holding something shown for attention that the person has not touched since."""
        with STATE_FILES_LOCK:
            by_window = self._read_unlocked().get(str(client_id), {})
        return frozenset(WindowId(window_id) for window_id in by_window)

    def note_shown(
        self, client_id: ClientId, window_id: WindowId, shown_at: datetime, live_window_ids: AbstractSet[WindowId]
    ) -> None:
        """Record that a show put something in the window for the client at ``shown_at``, dropping the client's
        entries for windows since gone."""
        with STATE_FILES_LOCK:
            clients = self._read_unlocked()
            by_window = {
                kept_id: kept_at
                for kept_id, kept_at in clients.get(str(client_id), {}).items()
                if kept_id in live_window_ids
            }
            by_window[str(window_id)] = shown_at
            clients[str(client_id)] = by_window
            self._write_unlocked(clients)

    def note_input(self, client_id: ClientId, window_id: WindowId, input_at: datetime) -> bool:
        """The person clicked or typed in the window at ``input_at``: what a show put there before then has been seen.
        Answers whether that cleared an entry (input from before the show clears nothing)."""
        with STATE_FILES_LOCK:
            clients = self._read_unlocked()
            by_window = clients.get(str(client_id), {})
            shown_at = by_window.get(str(window_id))
            if shown_at is None or input_at < shown_at:
                return False
            del by_window[str(window_id)]
            self._write_unlocked(clients)
        return True

    def forget_client(self, client_id: ClientId) -> bool:
        """Drop every entry of the client; answers whether there were any."""
        with STATE_FILES_LOCK:
            clients = self._read_unlocked()
            if str(client_id) not in clients:
                return False
            del clients[str(client_id)]
            self._write_unlocked(clients)
        return True
