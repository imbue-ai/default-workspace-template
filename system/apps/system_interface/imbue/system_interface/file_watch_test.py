"""Tests for the shared single-file watch."""

import threading
from pathlib import Path

from watchdog.events import DirModifiedEvent
from watchdog.events import FileDeletedEvent
from watchdog.events import FileModifiedEvent
from watchdog.events import FileMovedEvent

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


def test_a_tree_watch_is_scheduled_for_mutations_alone_and_wakes_on_one(tmp_path: Path) -> None:
    """Scheduled for the mutation events alone, so a read of the tree (the chat app lists each chat's marker folder
    every second) wakes nothing, while a change still does."""
    fired = threading.Event()
    observer = start_tree_watch(tmp_path, fired.set)
    assert observer is not None
    try:
        assert {emitter.watch.event_filter for emitter in observer.emitters} == {frozenset(MUTATION_EVENT_CLASSES)}
        (tmp_path / "chat-1").mkdir()
        assert fired.wait(timeout=5.0)
    finally:
        stop_file_watch(observer)


def test_a_file_watch_is_scheduled_for_mutations_alone_and_wakes_on_a_write(tmp_path: Path) -> None:
    fired = threading.Event()
    observer = start_file_watch(tmp_path / "apps.toml", fired.set)
    assert observer is not None
    try:
        assert {emitter.watch.event_filter for emitter in observer.emitters} == {frozenset(MUTATION_EVENT_CLASSES)}
        (tmp_path / "apps.toml").write_text("x")
        assert fired.wait(timeout=5.0)
    finally:
        stop_file_watch(observer)
