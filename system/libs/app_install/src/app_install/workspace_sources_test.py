from pathlib import Path

import pytest

from app_install.errors import WorkspaceSourceError
from app_install.workspace_sources import read_workspace_sources

_APP_PREFIX = "system/apps/notes"


def _project(tmp_path: Path, sources: str) -> Path:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "notes"\nversion = "0.1.0"\n\n{sources}')
    return tmp_path


def test_a_directory_with_no_project_depends_on_nothing(tmp_path: Path) -> None:
    assert read_workspace_sources(tmp_path, _APP_PREFIX) == ()


def test_only_paths_that_leave_the_app_are_workspace_sources(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        "[tool.uv.sources]\n"
        'app-schema = { path = "../../libs/app_schema", editable = true }\n'
        'chat = { path = "../chat" }\n'
        'vendored = { path = "vendor/vendored" }\n'
        'released = { git = "https://example.invalid/released", rev = "abc" }\n'
        'indexed = { index = "pypi" }\n',
    )

    assert read_workspace_sources(project, _APP_PREFIX) == ("system/libs/app_schema", "system/apps/chat")


def test_a_requirement_with_a_source_per_marker_names_each_path_once(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        "[tool.uv.sources]\n"
        "helper = [\n"
        "  { path = \"../../libs/helper\", marker = \"sys_platform == 'linux'\" },\n"
        "  { path = \"../../libs/helper\", marker = \"sys_platform == 'darwin'\" },\n"
        "]\n",
    )

    assert read_workspace_sources(project, _APP_PREFIX) == ("system/libs/helper",)


@pytest.mark.parametrize("path", ["../../../../elsewhere", "/opt/elsewhere", "../../../.."])
def test_a_path_that_leaves_the_workspace_is_refused(tmp_path: Path, path: str) -> None:
    project = _project(tmp_path, f'[tool.uv.sources]\nhelper = {{ path = "{path}" }}\n')

    with pytest.raises(WorkspaceSourceError, match="outside the workspace"):
        read_workspace_sources(project, _APP_PREFIX)


def test_a_project_file_that_does_not_parse_is_refused(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project\n")

    with pytest.raises(WorkspaceSourceError, match="cannot be read"):
        read_workspace_sources(tmp_path, _APP_PREFIX)
