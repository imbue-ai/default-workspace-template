"""Which code of the workspace a Python app's project depends on by path.

An app built in a workspace reaches the app SDK through a path into the workspace, and may import any other
library or built-in app the same way. Such an app runs only where those directories exist: inside a workspace
made from the template. A path that stays inside the app's own directory is the app's own code and travels
with it.
"""

import posixpath
import tomllib
from collections.abc import Mapping
from pathlib import Path

from app_install.errors import WorkspaceSourceError
from app_install.paths import PYPROJECT_FILENAME


def _source_paths(sources: Mapping[str, object]) -> list[str]:
    """Every ``path`` the sources name; a requirement has one source, or one per marker."""
    paths: list[str] = []
    for source in sources.values():
        for entry in source if isinstance(source, list) else [source]:
            if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                paths.append(entry["path"])
    return paths


def read_workspace_sources(project_directory: Path, app_prefix: str) -> tuple[str, ...]:
    """The repo-relative directories outside the app that the project at ``project_directory`` depends on by
    path, in order; none for a directory that holds no Python project. ``app_prefix`` is the app's own
    directory in the workspace, which the project's paths are relative to wherever its files are read from.

    Raises WorkspaceSourceError for a project file that does not parse, and for a path that leaves the
    workspace, which no other workspace could have.
    """
    project_file = project_directory / PYPROJECT_FILENAME
    if not project_file.is_file():
        return ()
    try:
        project = tomllib.loads(project_file.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise WorkspaceSourceError(f"{app_prefix}/{PYPROJECT_FILENAME} cannot be read: {e}") from e
    sources = project.get("tool", {}).get("uv", {}).get("sources", {})
    workspace_sources: list[str] = []
    for path in _source_paths(sources):
        resolved = posixpath.normpath(posixpath.join(app_prefix, path))
        if posixpath.isabs(path) or resolved == ".." or resolved.startswith("../"):
            raise WorkspaceSourceError(
                f"{app_prefix}/{PYPROJECT_FILENAME} depends on {path}, which is outside the workspace: no other "
                "workspace has it"
            )
        is_inside_app = resolved == app_prefix or resolved.startswith(f"{app_prefix}/")
        if not is_inside_app and resolved not in workspace_sources:
            workspace_sources.append(resolved)
    return tuple(workspace_sources)
