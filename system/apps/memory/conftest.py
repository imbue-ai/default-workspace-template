from pathlib import Path

import pytest
from flask.testing import FlaskClient

from agent_memory.folder import MemoryFolder
from agent_memory.paths import MemoryPaths
from agent_memory.paths import paths_under_repo_root
from memory_app.server import create_app


@pytest.fixture
def paths(tmp_path: Path) -> MemoryPaths:
    return paths_under_repo_root(tmp_path / "workspace")


@pytest.fixture
def folder(paths: MemoryPaths) -> MemoryFolder:
    return MemoryFolder(paths=paths)


@pytest.fixture
def registry_path(tmp_path: Path) -> Path:
    return tmp_path / "workspace" / "data" / ".state" / "apps.toml"


@pytest.fixture
def static_directory(tmp_path: Path) -> Path:
    directory = tmp_path / "static"
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text("<!doctype html><head><title>Memory</title></head><div id=app></div>")
    (directory / "assets" / "app.js").write_text("console.log('built');")
    return directory


@pytest.fixture
def client(folder: MemoryFolder, static_directory: Path, registry_path: Path) -> FlaskClient:
    return create_app(folder, static_directory, registry_path).test_client()


@pytest.fixture
def preview_client(paths: MemoryPaths, static_directory: Path, registry_path: Path) -> FlaskClient:
    """A client of the app as a preview boots it: over a read-only folder, refusing every change."""
    return create_app(MemoryFolder(paths=paths, is_read_only=True), static_directory, registry_path).test_client()
