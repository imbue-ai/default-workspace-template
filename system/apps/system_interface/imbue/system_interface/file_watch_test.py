"""Tests for the shared single-file watch."""

import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from watchdog.events import DirModifiedEvent
from watchdog.events import FileDeletedEvent
from watchdog.events import FileModifiedEvent
from watchdog.events import FileMovedEvent
from watchdog.observers.api import BaseObserver

from imbue.system_interface.file_watch import MUTATION_EVENT_CLASSES
from imbue.system_interface.file_watch import make_file_change_handler
from imbue.system_interface.file_watch import start_file_watch
from imbue.system_interface.file_watch import start_tree_watch
from imbue.system_interface.file_watch import stop_file_watch


def test_the_handler_fires_for_the_watched_file_alone(tmp_path: Path) -> None:
    fired: list[bool] = []
    handler = make_file_change_handler("apps.toml", lambda: fired.append(True))
    handler.on_modified(FileModifiedEvent(str(tmp_path / "apps.toml")))
    # An atomic replacement is a move whose destination is the file.
    handler.on_moved(FileMovedEvent(str(tmp_path / "apps.toml.tmp-1"), str(tmp_path / "apps.toml")))
    handler.on_deleted(FileDeletedEvent(str(tmp_path / "apps.toml")))
    handler.on_modified(FileModifiedEvent(str(tmp_path / "apps.toml.tmp-2")))
    handler.on_modified(DirModifiedEvent(str(tmp_path)))
    assert len(fired) == 3


def _start_file_watch_on_apps_toml(directory: Path, on_change: Callable[[], None]) -> BaseObserver | None:
    return start_file_watch(directory / "apps.toml", on_change)


def _make_a_chat_folder(directory: Path) -> None:
    (directory / "chat-1").mkdir()


def _write_apps_toml(directory: Path) -> None:
    (directory / "apps.toml").write_text("x")


@pytest.mark.parametrize(
    ("start_watch", "make_change"),
    [(start_tree_watch, _make_a_chat_folder), (_start_file_watch_on_apps_toml, _write_apps_toml)],
    ids=["tree", "file"],
)
def test_a_watch_is_scheduled_for_mutations_alone_and_wakes_on_one(
    tmp_path: Path,
    start_watch: Callable[[Path, Callable[[], None]], BaseObserver | None],
    make_change: Callable[[Path], None],
) -> None:
    """Scheduled for the mutation events alone, so a read of the watched folder (the chat app lists each chat's marker
    folder every second) wakes nothing, while a change still does."""
    fired = threading.Event()
    observer = start_watch(tmp_path, fired.set)
    assert observer is not None
    try:
        assert {emitter.watch.event_filter for emitter in observer.emitters} == {frozenset(MUTATION_EVENT_CLASSES)}
        make_change(tmp_path)
        assert fired.wait(timeout=5.0)
    finally:
        stop_file_watch(observer)
