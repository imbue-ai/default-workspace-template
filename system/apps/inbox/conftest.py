from collections.abc import Iterator
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from loguru import logger

from inbox_app.server import create_app
from inbox_app.settings import SettingsFile
from inbox_app.store import InboxStore
from inbox_app.testing import MovableClock
from inbox_app.testing import RecordingFileWriter
from inbox_app.testing import T0


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    """Every loguru line logged during the test, at every level, as ``"<LEVEL> <message>"``."""
    lines: list[str] = []
    handler_id = logger.add(
        lambda message: lines.append(f"{message.record['level'].name} {message.record['message']}"),
        level="TRACE",
        format="{message}",
    )
    try:
        yield lines
    finally:
        logger.remove(handler_id)


@pytest.fixture
def clock() -> MovableClock:
    return MovableClock(current=T0)


@pytest.fixture
def inbox_directory(tmp_path: Path) -> Path:
    """The inbox's data directory, which does not exist until the store first writes."""
    return tmp_path / "inbox"


@pytest.fixture
def settings_file(inbox_directory: Path) -> SettingsFile:
    return SettingsFile(path=inbox_directory / "settings.toml")


@pytest.fixture
def store(inbox_directory: Path, settings_file: SettingsFile, clock: MovableClock) -> InboxStore:
    return InboxStore.open(inbox_directory, settings_file, clock.now)


@pytest.fixture
def client(store: InboxStore) -> FlaskClient:
    """The app over ``store``, called from inside the workspace unless a test sends an identity header."""
    return create_app(store).test_client()


@pytest.fixture
def file_writer() -> RecordingFileWriter:
    return RecordingFileWriter()


@pytest.fixture
def recording_store(
    inbox_directory: Path, settings_file: SettingsFile, clock: MovableClock, file_writer: RecordingFileWriter
) -> InboxStore:
    """A store whose every write goes through ``file_writer``."""
    return InboxStore.open_with_file_writer(inbox_directory, settings_file, clock.now, file_writer.write_files)


@pytest.fixture
def recording_client(recording_store: InboxStore) -> FlaskClient:
    """The app over ``recording_store``, whose every write goes through ``file_writer``."""
    return create_app(recording_store).test_client()
