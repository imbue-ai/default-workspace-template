"""Where a new app's real build stands: the record ``app_build.py`` keeps while a worker builds the app behind its
sketch, and what ``mock_frame.py`` reads to learn which worker that is.
"""

from __future__ import annotations

import json
import os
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
    # How many of the recorded contract changes the current worker has been sent.
    changes_delivered: int
    # The side checkout's commit the lead checked, which is the one ``go-real`` applies.
    checked_commit: str | None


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
        changes_delivered=int(recorded["changes_delivered"]),
        checked_commit=recorded["checked_commit"],
    )


def write_record(app_name: str, repo_root: Path, record: BuildRecord) -> None:
    write_whole(
        repo_root / record_path(app_name), json.dumps(record._asdict(), indent=2)
    )


def worker_agent_id(app_name: str, repo_root: Path) -> str | None:
    """The agent id of the worker building ``app_name``; None with no build under way or no worker launched yet."""
    record = read_record(app_name, repo_root)
    return record.worker_agent_id if record is not None else None
