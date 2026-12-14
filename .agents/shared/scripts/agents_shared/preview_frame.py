"""What a preview frame is and what it says: shared by the frame's server and the scripts that put a frame up.

Kept apart from the server, which loads Flask and the workspace's theme library, so a script that only names a
frame's kind or window title does not pay for either.
"""

import json
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Final, NamedTuple

from app_registration import forward_port


class FrameKind(StrEnum):
    """What the framed page is; its value is the wrapper's ``--kind`` and what a frame's record stores."""

    # A proposed change to an app the user already has (update-app's previews).
    CHANGE = "change"
    # A new app's UI sketch (build-app): made-up content or a sample, up until the user
    # confirms its look and feel.
    MOCK = "mock"


class FrameCopy(NamedTuple):
    """What a frame of one kind says: its window title's prefix, and its confirming answer."""

    title_prefix: str
    confirm_label: str
    # What the confirming answer says in the chat that put the frame up: the user's explicit
    # confirmation, as the gate of the skill that showed the frame asks for it.
    confirm_message: str
    confirmed_status: str


FRAME_COPY_BY_KIND: Final[dict[FrameKind, FrameCopy]] = {
    FrameKind.CHANGE: FrameCopy(
        title_prefix="Preview",
        confirm_label="Looks good, apply it",
        confirm_message="Looks good, apply it.",
        confirmed_status="Sent to the chat. Applying the change now.",
    ),
    FrameKind.MOCK: FrameCopy(
        title_prefix="Sketch",
        confirm_label="Looks good",
        confirm_message="Looks good.",
        confirmed_status="Sent to the chat. Finalizing your app now.",
    ),
}

# The title bar every frame's window wears (the registry row's ``window.title_bar``): the shell draws it in the
# frame's pale warning colour, with a dashed outline where the app's icon would be.
FRAME_TITLE_BAR: Final[str] = "preview"

# The answer a sketch's frame carries once the real app is ready behind it and waits for the user's word.
SWITCH_LABEL: Final[str] = "Use the real app"
SWITCH_MESSAGE: Final[str] = "Use the real app."
SWITCHED_STATUS: Final[str] = "Sent to the chat. Switching to the real app now."

# What a sketch's page posts to its frame about its controls that are not built: one was used
# (with where, in the page's viewport), and which one the pointer or keyboard focus is on (its box,
# or null once it is on none).
NOT_BUILT_MESSAGE_TYPE: Final[str] = "sketch:not-built"
NOT_BUILT_HOVER_MESSAGE_TYPE: Final[str] = "sketch:not-built-hover"

_TITLE_SEPARATOR: Final[str] = ": "


def frame_window_title(kind: FrameKind, subject: str) -> str:
    """The frame's window title, such as "Sketch: Book Tracker": ``kind``'s prefix and what the frame shows,
    within the registry's cap on a display name."""
    prefix = f"{FRAME_COPY_BY_KIND[kind].title_prefix}{_TITLE_SEPARATOR}"
    room = forward_port.MAX_DISPLAY_NAME_LENGTH - len(prefix)
    return f"{prefix}{subject[:room].rstrip()}"


# Where in a frame's state directory its phase is recorded, while it shows anything but the framed page with its
# answers.
PHASE_RECORD_FILENAME: Final[str] = "phase.json"


class RecordedPhase(StrEnum):
    """What a frame's phase record says is going on; with no record, the frame shows its page and its answers."""

    # The agent is changing what the frame shows.
    REBUILDING = "rebuilding"
    # The user accepted the sketch and the real app is not on screen yet.
    FINALIZING = "finalizing"
    # The real app is ready behind the sketch, and replaces it on the user's word.
    REAL_APP_READY = "real-app-ready"


class FramePhase(StrEnum):
    """What a frame shows: the framed page with its answers, a loading animation in the page's place while an agent
    works on what comes next, or the page with the one answer that swaps the real app in."""

    READY = "ready"
    REBUILDING = "rebuilding"
    # The chat that started the rebuild went idle before ending it.
    REBUILD_STOPPED = "rebuild-stopped"
    FINALIZING = "finalizing"
    # Neither the chat finalizing the app nor its worker is busy, and the app is not real yet.
    FINALIZING_STOPPED = "finalizing-stopped"
    REAL_APP_READY = "real-app-ready"


class PhaseRecord(NamedTuple):
    """A frame's recorded phase, and whose work the frame watches to tell it still going from stopped.

    ``chat_id`` is the chat doing the rebuild or the finalizing, and ``worker_agent_id`` the worker building the
    real app behind a sketch being finalized. With neither to watch, the phase reads as going until the record
    goes.
    """

    phase: RecordedPhase
    chat_id: str | None = None
    worker_agent_id: str | None = None


def write_phase_record(path: Path, record: PhaseRecord) -> None:
    """Record ``record`` at ``path`` whole: the frame's server reads it every second, so it is written beside the
    record and moved into place, never seen half-written."""
    staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    staged.write_text(json.dumps(record._asdict()))
    staged.replace(path)


def _recorded_id(recorded: dict[str, object], key: str) -> str | None:
    """The agent or chat id ``recorded`` holds under ``key``; raises ValueError for anything but a non-empty string
    or nothing."""
    value = recorded.get(key)
    if value is None:
        return None
    if isinstance(value, str) and value:
        return value
    raise ValueError(f"{key} is {value!r}")


def read_phase_record(path: Path) -> PhaseRecord | None:
    """The phase recorded at ``path``, or None when none is; a record that cannot be read counts as a rebuild with
    no chat to watch, so the frame never shows a page that may be half-made."""
    try:
        recorded = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        sys.stderr.write(
            f"frame state: could not read the phase record {path}: {exc}\n"
        )
        return PhaseRecord(RecordedPhase.REBUILDING)
    try:
        if not isinstance(recorded, dict):
            raise ValueError("it is not an object")
        return PhaseRecord(
            phase=RecordedPhase(recorded["phase"]),
            chat_id=_recorded_id(recorded, "chat_id"),
            worker_agent_id=_recorded_id(recorded, "worker_agent_id"),
        )
    except (KeyError, ValueError) as exc:
        sys.stderr.write(
            f"frame state: the phase record {path} is malformed ({exc!r}): {recorded!r}\n"
        )
        return PhaseRecord(RecordedPhase.REBUILDING)
