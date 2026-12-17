from collections.abc import Iterator
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from loguru import logger

from agent_memory.folder import MemoryFolder
from agent_memory.mock_memory_folder_test import BusyIndexMemoryFolder
from agent_memory.notes import NoteFiles
from agent_memory.paths import MemoryPaths
from agent_memory.paths import paths_under_repo_root
from agent_memory.testing import ChangeCounter
from agent_memory.testing import PREVIEW_REFUSAL
from agent_memory.testing import note_routes_app


@pytest.fixture
def warnings_logged() -> Iterator[list[str]]:
    """Every loguru warning (or worse) logged while the test runs."""
    messages: list[str] = []
    handler_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        yield messages
    finally:
        logger.remove(handler_id)


@pytest.fixture
def paths(tmp_path: Path) -> MemoryPaths:
    return paths_under_repo_root(tmp_path / "workspace")


@pytest.fixture
def notes(paths: MemoryPaths) -> NoteFiles:
    return NoteFiles(memory_dir=paths.memory_dir)


@pytest.fixture
def folder(paths: MemoryPaths) -> MemoryFolder:
    return MemoryFolder(paths=paths)


@pytest.fixture
def change_counter() -> ChangeCounter:
    return ChangeCounter()


@pytest.fixture
def note_client(folder: MemoryFolder, change_counter: ChangeCounter) -> FlaskClient:
    """A client of the note routes over the test folder, with changes allowed."""
    return note_routes_app(folder, None, change_counter).test_client()


@pytest.fixture
def refused_note_client(folder: MemoryFolder, change_counter: ChangeCounter) -> FlaskClient:
    """A client of the note routes as a preview serves them: every change refused."""
    return note_routes_app(folder, PREVIEW_REFUSAL, change_counter).test_client()


@pytest.fixture
def busy_index_note_client(paths: MemoryPaths, change_counter: ChangeCounter) -> FlaskClient:
    """A client of the note routes over a folder whose index never holds still long enough to be rewritten."""
    return note_routes_app(BusyIndexMemoryFolder(paths=paths), None, change_counter).test_client()
