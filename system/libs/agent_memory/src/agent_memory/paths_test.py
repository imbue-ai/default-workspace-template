from pathlib import Path

import pytest

from agent_memory.paths import paths_from_environment


def test_the_environment_s_repo_root_holds_the_notes_and_the_library_s_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_MEMORY_REPO_ROOT", str(tmp_path))
    paths = paths_from_environment()
    assert paths.memory_dir == tmp_path / "data" / "memories"
    assert paths.state_dir == tmp_path / "data" / ".apps" / "memory"
    assert paths.lock_path == tmp_path / "data" / ".apps" / "memory" / "lock"


def test_without_the_variable_the_current_directory_is_the_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_MEMORY_REPO_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert paths_from_environment().memory_dir == tmp_path / "data" / "memories"
