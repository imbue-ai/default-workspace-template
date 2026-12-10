"""The workspace colour (docs/system/blueprint/design-system-rollout/): the colour Imbue Studio keeps as the ``color``
label of the workspace's primary agent, read by the shell and kept where every app serves its keys from.

The shell reads the label when it starts, and again whenever Imbue Studio says it changed (the
``minds:workspace-color`` embedder message), so a pick in Imbue Studio recolours every open window at once. The
message names the colour, which the shell wears at once, since Studio announces a pick before its write of the label
lands; it then rereads the label until the label says that colour or the wait runs out, and keeps what the label says
then. What was read of the label before a pick was announced is dropped, and so is an earlier pick: the last word
after a pick is the label its own rereads end on, or a later pick. A change is announced with ``themes_changed``,
whose catalog carries the colour's revision.

The label is read from mngr's agent records under the host directory, with plain JSON parsing and no mngr import or
subprocess, as the workspace's name is (workspace_name.py): a read costs a few small file reads, not a run of mngr."""

import json
import threading
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import Final

from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr
from workspace_themes.workspace_color import WorkspaceColorRecord
from workspace_themes.workspace_color import normalize_hex
from workspace_themes.workspace_color import read_workspace_color
from workspace_themes.workspace_color import write_workspace_color

from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.avatar.status import ENV_MNGR_HOST_DIR
from imbue.system_interface.workspace_name import AGENTS_DIRNAME
from imbue.system_interface.workspace_name import RECORD_FILENAME

# The primary agent carries the workspace's colour in Imbue Studio; the services agent beside it on the host does
# not, so the read takes the agent marked primary.
PRIMARY_AGENT_LABEL: Final[str] = "is_primary"
WORKSPACE_COLOR_LABEL: Final[str] = "color"
# Imbue Studio announces a pick as it shows it, before its write of the label has landed: the shell wears the pick at
# once and rereads the label on this beat until the label says it, for at most this long.
REREAD_INTERVAL_SECONDS: Final[float] = 0.5
REREAD_WINDOW_SECONDS: Final[float] = 15.0


@pure
def color_label_of(agent_records: Any) -> str | None:
    """The normalized ``color`` label of the first agent record marked primary that has one."""
    for record in agent_records if isinstance(agent_records, list) else []:
        labels = record.get("labels") if isinstance(record, dict) else None
        if not isinstance(labels, dict) or labels.get(PRIMARY_AGENT_LABEL) != "true":
            continue
        value = labels.get(WORKSPACE_COLOR_LABEL)
        normalized = normalize_hex(value) if isinstance(value, str) else None
        if normalized is not None:
            return normalized
    return None


def read_agent_records(host_directory: Path | None) -> list[Any]:
    """Every agent record on this host, parsed; none outside a workspace. Raises OSError or ValueError when the
    records cannot be listed or one cannot be parsed, so a half-written record never reads as no colour."""
    if host_directory is None:
        return []
    agents_directory = host_directory / AGENTS_DIRNAME
    if not agents_directory.is_dir():
        return []
    return [
        json.loads(record_path.read_text(encoding="utf-8"))
        for record_path in sorted(agents_directory.glob(f"*/{RECORD_FILENAME}"))
    ]


def host_directory_of(environ: Mapping[str, str]) -> Path | None:
    """mngr's host directory for a process with ``environ``, or None outside a workspace."""
    host_directory = environ.get(ENV_MNGR_HOST_DIR, "")
    return Path(host_directory) if host_directory else None


class WorkspaceColorKeeper(MutableModel):
    """Reads the workspace colour label and keeps it in ``state_path``, announcing a change through ``on_changed``."""

    state_path: Path = Field(frozen=True, description="Where the colour is kept for every app to serve")
    on_changed: Callable[[], None] = Field(frozen=True, description="Called after the kept colour changed")
    list_agents: Callable[[], Any] = Field(
        frozen=True, description="Reads this host's agent records (read_agent_records, or a stand-in for tests)"
    )
    reread_interval_seconds: float = Field(
        frozen=True, default=REREAD_INTERVAL_SECONDS, description="How often a pick waiting on its label rereads it"
    )
    reread_window_seconds: float = Field(
        frozen=True, default=REREAD_WINDOW_SECONDS, description="How long a pick waits for its label to say it"
    )
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _stop: threading.Event = PrivateAttr(default_factory=threading.Event)
    # How many picks have been announced: a newer pick ends an older one's wait, and nothing read or announced before
    # it replaces it.
    _generation: int = PrivateAttr(default=0)

    def read(self) -> WorkspaceColorRecord:
        return read_workspace_color(self.state_path)

    def stop(self) -> None:
        self._stop.set()

    def _keep(self, record: WorkspaceColorRecord, generation: int) -> None:
        """Keep ``record`` and announce it, unless a pick has been announced since ``generation`` was read."""
        with self._lock:
            if generation != self._generation or record == self.read():
                return
            try:
                write_workspace_color(self.state_path, record)
            except OSError as e:
                logger.warning("Could not keep the workspace colour {}: {}", record.hex, e)
                return
        logger.info("The workspace colour is now {}", record.hex or "the default")
        self.on_changed()

    def _read_label(self) -> WorkspaceColorRecord | None:
        try:
            listing = self.list_agents()
        except (OSError, ValueError) as e:
            logger.warning("Could not read the workspace colour label: {}", e)
            return None
        return WorkspaceColorRecord(hex=color_label_of(listing))

    def refresh(self) -> None:
        """Read the label and keep it; a read that fails keeps the colour already kept, and so does one a pick was
        announced during, whose own rereads keep the label."""
        generation = self._generation
        label = self._read_label()
        if label is not None:
            self._keep(label, generation)

    def refresh_until(self, announced_hex: str | None) -> None:
        """Wear the colour Imbue Studio announced at once, then reread the label until it says that colour, and keep
        what it says then. A label that never comes to say it within the window is kept as it is: the label has the
        last word."""
        announced = normalize_hex(announced_hex) if announced_hex is not None else None
        if announced is None:
            self.refresh()
            return
        with self._lock:
            self._generation += 1
            generation = self._generation
        self._keep(WorkspaceColorRecord(hex=announced), generation)
        attempts = max(1, int(self.reread_window_seconds / self.reread_interval_seconds))
        label: WorkspaceColorRecord | None = None
        for _ in range(attempts):
            if generation != self._generation:
                return
            label = self._read_label()
            if label is not None and label.hex == announced:
                # Kept below all the same: a read of the label made while the pick waited may have replaced the pick.
                break
            if self._stop.wait(self.reread_interval_seconds):
                return
        if label is not None:
            self._keep(label, generation)

    def refresh_in_background(self, announced_hex: str | None = None) -> None:
        """``refresh_until`` on a thread of its own, so a pick's rereads never hold the shell's start or a request."""
        threading.Thread(
            target=self.refresh_until, args=(announced_hex,), daemon=True, name="workspace-color-refresh"
        ).start()
