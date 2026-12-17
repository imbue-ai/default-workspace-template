import json
from pathlib import Path
from typing import Final

from flask import Flask
from pydantic import Field

from agent_memory.data_types import ChangePlace
from agent_memory.data_types import NoteDraft
from agent_memory.folder import MemoryFolder
from agent_memory.note_routes import NOTE_ROUTE_TABLE
from agent_memory.note_routes import register_note_routes
from agent_memory.paths import MemoryPaths
from agent_memory.primitives import NoteId
from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.imbue_common.mutable_model import MutableModel

TEST_CHAT_ID: Final[str] = "chat-7f3a1c"
PREVIEW_REFUSAL: Final[str] = "This is a preview of the memories; they are changed from the live workspace."
VISITOR_IDENTITY_HEADER: Final[str] = json.dumps(
    {"owner": False, "user_id": "user-visitor-5c1e", "email": "visitor@example.com"}
)


def note_draft(title: str, summary: str, body: str) -> NoteDraft:
    return NoteDraft(title=title, summary=summary, kind="user", body=body)


def place_in_turn(turn_event_id: str, after_event_id: str) -> ChangePlace:
    return ChangePlace(chat_id=TEST_CHAT_ID, after_event_id=after_event_id, turn_event_id=turn_event_id)


def write_as_agent(paths: MemoryPaths, file_name: str, text: str) -> None:
    """Write a file in the memory folder the way an agent does: straight to disk, without the library."""
    paths.memory_dir.mkdir(parents=True, exist_ok=True)
    (paths.memory_dir / file_name).write_text(text)


def append_as_agent(paths: MemoryPaths, file_name: str, text: str) -> None:
    paths.memory_dir.mkdir(parents=True, exist_ok=True)
    with (paths.memory_dir / file_name).open("a") as handle:
        handle.write(text)


def note_text(name: str, description: str, body: str) -> str:
    return f"---\nname: {name}\ndescription: {description}\nmetadata:\n  type: user\n---\n\n{body}\n"


def every_file_text_under(directory: Path) -> str:
    """Every file under a directory, read as text, joined: what a test searches for a note's text."""
    return "\n".join(
        path.read_text(encoding="utf-8", errors="replace") for path in sorted(directory.rglob("*")) if path.is_file()
    )


def create_notes_in_a_loop(paths: MemoryPaths, title_prefix: str, count: int) -> None:
    """A second process's work: create ``count`` notes through its own MemoryFolder."""
    folder = MemoryFolder(paths=paths)
    for number in range(count):
        folder.create_note(note_draft(f"{title_prefix} {number}", "made in a loop", f"note {number}"))


def save_a_note_in_a_loop(paths: MemoryPaths, note_id: str, count: int) -> None:
    """A second process's work: save one note ``count`` times through its own MemoryFolder, each save a new text."""
    folder = MemoryFolder(paths=paths)
    for number in range(count):
        note = folder.get_note(NoteId(note_id))
        folder.update_note(
            note.id,
            note.version,
            NoteDraft(title=note.title, summary=f"saved {number}", kind=note.kind, body=note.body),
        )


class ChangeCounter(MutableModel):
    """Counts the calls of the note routes' ``on_changed``."""

    count: int = Field(default=0, description="How many times the routes said the notes changed")

    def heard(self) -> None:
        self.count = self.count + 1


def note_routes_app(folder: MemoryFolder, refusal: str | None, counter: ChangeCounter) -> Flask:
    """An app serving only the note routes, with their route table kept so every answer is checked against it."""
    application = Flask("note_routes_test")
    register_api_schema_route(
        application,
        DEFAULT_API_SCHEMA_PATH,
        title="Notes",
        description="The note routes",
        route_table=NOTE_ROUTE_TABLE,
    )
    register_note_routes(application, folder, refusal, counter.heard)
    return application
