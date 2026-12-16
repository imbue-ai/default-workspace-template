"""The Apps view: the apps the user built or installed, what each holds in memory and on disk, and whether it runs.

Only the apps the registry lists under the user priority that have a record (``system/config/apps/<name>.toml``,
which ``app-install`` writes for an app built or installed and which its uninstall takes) are listed: the built-in
ones, a few of which share the user priority, are the workspace itself and are never removed. An app's disk is its
folder under ``system/apps/`` (named by its record; its ``.venv`` is a link into a cache shared with the other apps,
so it is not counted) and its stored data under ``data/.apps/<name>/``, measured by one ``du`` that is reused for a
minute, since the view polls and the figures change slowly. Its memory is the Apps row of the overview's breakdown,
which this module reads from the snapshot every window shares.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from app_manifest.errors import AppRecordNotFoundError, RecordLoadError
from app_manifest.records import load_record

from system_monitor import disk

APPS_DIR: Final[Path] = Path("system/apps")
USER_PRIORITY: Final[str] = "user"
APPS_USAGE_ROW_ID: Final[str] = "apps"


def package_of(repo_root: Path, name: str) -> str | None:
    """The app's folder under ``system/apps/``, from its record; None when it has no readable record."""
    try:
        return load_record(repo_root, name).package
    except (AppRecordNotFoundError, RecordLoadError):
        return None


def user_app_rows(
    repo_root: Path, registry_rows: Sequence[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """The registry rows of the apps the user built or installed (of the user priority, with a record), by display
    name."""
    rows = [
        row
        for row in registry_rows
        if row.get("priority") == USER_PRIORITY
        and row.get("name")
        and package_of(repo_root, str(row["name"])) is not None
    ]
    return sorted(
        rows, key=lambda row: str(row.get("display_name") or row["name"]).lower()
    )


def memory_by_display_name(usage: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """App display name -> the memory the overview's Apps row credits it with (the row's items are named so)."""
    return {
        str(item["name"]): int(item["bytes"])
        for row in usage
        if row.get("id") == APPS_USAGE_ROW_ID
        for item in row.get("items", ())
    }


def measure_disk(
    repo_root: Path,
    rows: Sequence[Mapping[str, Any]],
    measure: disk.Measure = disk.du_bytes,
) -> dict[str, int | None]:
    """App name -> what its folder and its stored data take, from one walk; None for each when the walk failed."""
    paths_by_name: dict[str, list[Path]] = {}
    for row in rows:
        name = str(row["name"])
        package = package_of(repo_root, name)
        paths = [repo_root / disk.APP_DATA_DIR / name]
        if package is not None:
            paths.append(repo_root / APPS_DIR / package)
        paths_by_name[name] = paths
    measured = measure([path for paths in paths_by_name.values() for path in paths], [])
    if measured is None:
        return {name: None for name in paths_by_name}
    return {
        name: sum(measured.by_path.get(path, 0) for path in paths)
        for name, paths in paths_by_name.items()
    }


def list_apps(
    repo_root: Path,
    registry_rows: Sequence[Mapping[str, Any]],
    running_programs: Mapping[str, int],
    usage: Sequence[Mapping[str, Any]],
    disk_by_name: Mapping[str, int | None],
) -> list[dict[str, Any]]:
    """The Apps view's rows, by display name."""
    memory = memory_by_display_name(usage)
    listed: list[dict[str, Any]] = []
    for row in user_app_rows(repo_root, registry_rows):
        name = str(row["name"])
        program = str(row.get("program") or "")
        display_name = str(row.get("display_name") or name)
        is_running = program in running_programs
        listed.append(
            {
                "name": name,
                "display_name": display_name,
                "description": str(row.get("description") or ""),
                "icon": str(row.get("icon") or ""),
                "is_running": is_running,
                "memory_bytes": memory.get(display_name, 0) if is_running else None,
                "disk_bytes": disk_by_name.get(name),
            }
        )
    return listed
