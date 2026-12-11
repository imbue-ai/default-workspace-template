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
        confirm_label="Looks good, build it",
        confirm_message="Looks good, build it.",
        confirmed_status="Sent to the chat. Building the real app now.",
    ),
}

# The title bar every frame's window wears (the registry row's ``window.title_bar``): the shell draws it in the
# frame's pale warning colour, with a dashed outline where the app's icon would be.
FRAME_TITLE_BAR: Final[str] = "preview"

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


# Where in a frame's state directory its rebuild in progress is recorded, while the agent changes
# what the frame shows in answer to the user's feedback.
REBUILDING_MARKER_FILENAME: Final[str] = "rebuilding.json"


class FramePhase(StrEnum):
    """What a frame shows: the framed page with its answers, or, during a rebuild, a loading animation in its place."""

    READY = "ready"
    # The agent is changing what the frame shows.
    REBUILDING = "rebuilding"
    # The chat that started the rebuild went idle before ending it.
    STOPPED = "stopped"


class RebuildingMarker(NamedTuple):
    """A frame's rebuild in progress: the chat doing it, which the frame watches to tell a rebuild still going from
    one whose agent stopped (None: no chat to watch, so it reads as going until it ends)."""

    chat_id: str | None


def write_rebuilding_marker(path: Path, marker: RebuildingMarker) -> None:
    """Record ``marker`` at ``path`` whole: the frame's server reads it every second, so it is written beside the
    record and moved into place, never seen half-written."""
    staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    staged.write_text(json.dumps(marker._asdict()))
    staged.replace(path)


def read_rebuilding_marker(path: Path) -> RebuildingMarker | None:
    """The rebuild recorded at ``path``, or None when none is; a record that cannot be read still counts as a
    rebuild, with no chat to watch."""
    try:
        recorded = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        sys.stderr.write(
            f"frame state: could not read the rebuild record {path}: {exc}\n"
        )
        return RebuildingMarker(chat_id=None)
    chat_id = recorded.get("chat_id") if isinstance(recorded, dict) else None
    if not isinstance(recorded, dict) or not (
        chat_id is None or (isinstance(chat_id, str) and chat_id)
    ):
        sys.stderr.write(
            f"frame state: the rebuild record {path} names no chat: {recorded!r}\n"
        )
        return RebuildingMarker(chat_id=None)
    return RebuildingMarker(chat_id=chat_id)
