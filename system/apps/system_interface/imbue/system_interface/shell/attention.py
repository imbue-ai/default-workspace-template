"""Windows shown for attention: per client, the windows an app's or agent's ``show`` put on screen that the person
has not touched since, in ``attention_windows.json`` (desktop contracts.md section 4.4a).

A window ``show`` raised, repointed, or opened for an app or an agent holds something put there for the person to
see. Until the person reaches that window after the show (a click or a key press in it, focus landing in a page that
reports no input with nothing of the shell's behind it, or bringing it to the front themselves), nobody has seen it:
the screen can be on with nobody at it (a sleeping laptop's brief wakes keep the shell's socket connected). The ``show`` rule never repoints such a
window, so a second show cannot replace what the first one put up unseen (contracts.md section 8).
"""

from collections.abc import Callable
from collections.abc import Set as AbstractSet
from datetime import datetime
from pathlib import Path
from typing import Final

from pydantic import AwareDatetime
from pydantic import Field
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import WindowId

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import parse_versioned_document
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
        document = parse_versioned_document(
            read_json_object(self._path()), AttentionWindowsDocument, ATTENTION_WINDOWS_FILE_VERSION, self._path()
        )
        if document is None:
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
        self,
        client_id: ClientId,
        window_id: WindowId,
        shown_at: datetime,
        live_window_ids: Callable[[], AbstractSet[WindowId]],
    ) -> None:
        """Record that a show put something in the window for the client at ``shown_at``, dropping the client's
        entries for windows since gone. ``live_window_ids`` is read under the lock, so a window another show opened and
        held between the caller's read and this write is not pruned."""
        with STATE_FILES_LOCK:
            clients = self._read_unlocked()
            live = live_window_ids()
            by_window = {
                kept_id: kept_at for kept_id, kept_at in clients.get(str(client_id), {}).items() if kept_id in live
            }
            by_window[str(window_id)] = shown_at
            clients[str(client_id)] = by_window
            self._write_unlocked(clients)

    def note_attended(self, client_id: ClientId, window_id: WindowId, attended_at: datetime) -> None:
        """The person reached the window at ``attended_at`` (clicked or typed in it, or brought it to the front): what
        a show put there before then has been seen, and nothing from before the show clears it."""
        with STATE_FILES_LOCK:
            clients = self._read_unlocked()
            by_window = clients.get(str(client_id), {})
            shown_at = by_window.get(str(window_id))
            if shown_at is None or attended_at < shown_at:
                return
            del by_window[str(window_id)]
            self._write_unlocked(clients)

    def forget_client(self, client_id: ClientId) -> bool:
        """Drop every entry of the client; answers whether there were any."""
        with STATE_FILES_LOCK:
            clients = self._read_unlocked()
            if str(client_id) not in clients:
                return False
            del clients[str(client_id)]
            self._write_unlocked(clients)
        return True
