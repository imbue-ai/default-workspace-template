"""Where a new app's real build stands: the record ``app_build.py`` keeps while a worker builds the app behind its
sketch, and what ``mock_frame.py`` reads to learn which worker that is.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Final, NamedTuple

BUILDS_DIRECTORY: Final[Path] = Path("data/.tasks/build-app")


class BuildRecord(NamedTuple):
    """Where an app's build stands: which worker is building it, and what has reached that worker."""

    # Counts the workers launched for the build; a relaunch starts the next one.
    generation: int
    # Branches the current worker's task names as earlier work to draw on.
    reference_branches: tuple[str, ...]
    # The lead's staged fetch scripts and sample, for an app over fetched data.
    staged_scripts: str | None
    # The current worker's agent id, once its launch has delivered its task.
    worker_agent_id: str | None
    # The commit holding the scaffolded app, once the lead has scaffolded it and given the build its contract
    # (``contract.md`` beside the record). The worker may have been created before that commit.
    scaffold_commit: str | None
    # Whether the current worker has been sent the contract.
    is_contract_delivered: bool
    # How many of the recorded contract changes the current worker has been sent.
    changes_delivered: int
    # How many ``done`` reports of the current worker had been handed over when it was last sent the contract or
    # a change: it has finished once more have been.
    done_reports_when_last_sent: int
    # Whether the lead took the build over: the worker is gone, and what it committed is in the live checkout.
    is_taken_over: bool


def build_directory(app_name: str) -> Path:
    return BUILDS_DIRECTORY / app_name


def record_path(app_name: str) -> Path:
    return build_directory(app_name) / "build.json"


def write_whole(path: Path, text: str) -> None:
    """Write ``path`` in one step: the background ``wait`` and the lead's own commands read and write the same
    files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    staged.write_text(text)
    staged.replace(path)


def read_record(app_name: str, repo_root: Path) -> BuildRecord | None:
    """The app's build record, or None when no build of it is under way."""
    try:
        recorded = json.loads((repo_root / record_path(app_name)).read_text())
    except FileNotFoundError:
        return None
    return BuildRecord(
        generation=int(recorded["generation"]),
        reference_branches=tuple(recorded["reference_branches"]),
        staged_scripts=recorded["staged_scripts"],
        worker_agent_id=recorded["worker_agent_id"],
        scaffold_commit=recorded["scaffold_commit"],
        is_contract_delivered=bool(recorded["is_contract_delivered"]),
        changes_delivered=int(recorded["changes_delivered"]),
        done_reports_when_last_sent=int(recorded["done_reports_when_last_sent"]),
        is_taken_over=bool(recorded["is_taken_over"]),
    )


def write_record(app_name: str, repo_root: Path, record: BuildRecord) -> None:
    write_whole(
        repo_root / record_path(app_name), json.dumps(record._asdict(), indent=2)
    )


@contextlib.contextmanager
def build_locked(app_name: str, repo_root: Path) -> Generator[None]:
    """Hold the app's build to this process: the background ``wait`` and the lead's own commands each read the
    record, send the worker what it is owed and write the record back, and two doing so at once would send a
    thing twice or lose one's write."""
    lock_path = repo_root / build_directory(app_name) / ".lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def update_record(
    app_name: str, repo_root: Path, change: Callable[[BuildRecord], BuildRecord]
) -> BuildRecord | None:
    """Apply ``change`` to the app's build record, with the build held; the record as written, or None when no
    build is under way."""
    with build_locked(app_name, repo_root):
        record = read_record(app_name, repo_root)
        if record is None:
            return None
        changed = change(record)
        write_record(app_name, repo_root, changed)
        return changed


def worker_agent_id(app_name: str, repo_root: Path) -> str | None:
    """The agent id of the worker building ``app_name``; None with no build under way or no worker launched yet."""
    record = read_record(app_name, repo_root)
    return record.worker_agent_id if record is not None else None
