from collections.abc import Iterator
from pathlib import Path

import pytest

from manage_routines_skill.testing import (
    OTHER_ZONE,
    FakeGateway,
    make_workspace_timezone_paths,
    serving_fake_gateway,
)
from manage_routines_skill.workspace_timezone import TimezonePaths


@pytest.fixture
def gateway() -> Iterator[FakeGateway]:
    with serving_fake_gateway() as fake:
        yield fake


@pytest.fixture
def paths(tmp_path: Path) -> TimezonePaths:
    """A workspace on OTHER_ZONE, recorded but not chosen by the user."""
    return make_workspace_timezone_paths(
        tmp_path, container_zone=OTHER_ZONE, recorded_zone=OTHER_ZONE
    )


@pytest.fixture
def unwritable_dir(tmp_path: Path) -> Path:
    """A directory path that is a regular file, so creating anything under it fails."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    return blocker
