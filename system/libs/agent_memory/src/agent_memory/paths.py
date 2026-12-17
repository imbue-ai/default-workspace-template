import os
from pathlib import Path
from typing import Final

from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel

MEMORY_DIR: Final[Path] = Path("data/memories")
STATE_DIR: Final[Path] = Path("data/.apps/memory")
INDEX_FILE_NAME: Final[str] = "MEMORY.md"
NOTE_SUFFIX: Final[str] = ".md"
LAST_SEEN_FILENAME: Final[str] = "last_seen.json"
CHANGES_DIRNAME: Final[str] = "changes"
REMOVALS_FILENAME: Final[str] = "removals.json"
CONVERSIONS_FILENAME: Final[str] = "conversions.json"
LOCK_FILENAME: Final[str] = "lock"

# Names another checkout; absent, the repo root is the current directory, which supervisord sets to the workspace
# checkout for every app.
REPO_ROOT_ENV: Final[str] = "AGENT_MEMORY_REPO_ROOT"


class MemoryPaths(FrozenModel):
    """Where the notes live, and where the library keeps its own state about them."""

    memory_dir: Path = Field(description="The folder of notes the agents read and write")
    state_dir: Path = Field(
        description="The library's state: the last-seen copy of the notes, the change records, the removals, the "
        "conversions, the lock"
    )

    @property
    def index_path(self) -> Path:
        return self.memory_dir / INDEX_FILE_NAME

    @property
    def last_seen_path(self) -> Path:
        return self.state_dir / LAST_SEEN_FILENAME

    @property
    def changes_dir(self) -> Path:
        return self.state_dir / CHANGES_DIRNAME

    @property
    def removals_path(self) -> Path:
        return self.state_dir / REMOVALS_FILENAME

    @property
    def conversions_path(self) -> Path:
        return self.state_dir / CONVERSIONS_FILENAME

    @property
    def lock_path(self) -> Path:
        return self.state_dir / LOCK_FILENAME


def paths_under_repo_root(repo_root: Path) -> MemoryPaths:
    return MemoryPaths(memory_dir=repo_root / MEMORY_DIR, state_dir=repo_root / STATE_DIR)


def paths_from_environment() -> MemoryPaths:
    """The paths under the repo root the environment names, else under the current directory."""
    named = os.environ.get(REPO_ROOT_ENV)
    return paths_under_repo_root(Path(named) if named else Path.cwd())
