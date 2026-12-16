"""Which of the apps a workspace holds are its user's: the ones built in it, and the ones installed from someone
else's repository, as opposed to the ones the template came with."""

from collections.abc import Iterable
from collections.abc import Iterator
from pathlib import Path
from pathlib import PurePosixPath
from typing import Final

from loguru import logger

from app_manifest.errors import ManifestLoadError
from app_manifest.manifest import APPS_DIRECTORY_PARTS
from app_manifest.manifest import MANIFEST_FILENAME
from app_manifest.manifest import load_manifest
from app_manifest.primitives import AppName
from app_manifest.records import AppOrigin
from app_manifest.records import app_directory_prefix
from app_manifest.records import load_all_records
from app_manifest.registry import read_registry
from app_manifest.workspace_graph import read_python_members
from app_manifest.workspace_graph import read_user_packages

_APPS_DIRECTORY: Final[str] = "/".join(APPS_DIRECTORY_PARTS)


def _user_app_origin_by_directory(repo_root: Path) -> dict[str, AppOrigin]:
    """Where each user app came from, by its directory under the apps directory relative to the repo root. A
    directory an app record names came from where the record says: that is how an app with a manifest and no
    package (a wrapped server) is known, and an app whose record says it was installed is someone else's, changed
    here or not. A package the root ``pyproject.toml`` does not list, which no record names, was built here."""
    recorded = {app_directory_prefix(record): record.origin for record in load_all_records(repo_root)}
    unlisted = {
        directory: AppOrigin.LOCAL
        for directory in read_user_packages(repo_root, read_python_members(repo_root))
        if PurePosixPath(directory).parent.as_posix() == _APPS_DIRECTORY
    }
    return unlisted | recorded


def _app_names(repo_root: Path, directories: Iterable[str]) -> Iterator[AppName]:
    """The name the app in each of ``directories`` registers under: its manifest's. A directory with no manifest
    is not an app, and one whose manifest does not load (logged) cannot have registered."""
    for directory in directories:
        manifest_path = repo_root / directory / MANIFEST_FILENAME
        if not manifest_path.is_file():
            continue
        try:
            manifest = load_manifest(manifest_path, repo_root=repo_root)
        except ManifestLoadError as e:
            logger.warning("Not counting {} as a user app, because its manifest does not load: {}", directory, e)
            continue
        yield manifest.name


def _user_app_names(repo_root: Path, registry: Path, origins: frozenset[AppOrigin]) -> tuple[AppName, ...]:
    """The user apps that came from one of ``origins`` and that the registry holds as apps a person can open (a
    row that is neither ``system`` nor ``internal``), by name."""
    openable_names = {row.name for row in read_registry(registry) if not row.system and not row.internal}
    if not openable_names:
        return ()
    directories = [
        directory for directory, origin in _user_app_origin_by_directory(repo_root).items() if origin in origins
    ]
    return tuple(sorted({name for name in _app_names(repo_root, directories) if name in openable_names}))


def user_built_app_names(repo_root: Path, registry: Path) -> tuple[AppName, ...]:
    """The apps the user of the workspace at ``repo_root`` built that the registry at ``registry`` holds, by name.

    Such an app is a row that is neither ``system`` nor ``internal`` and that an app the user built registered,
    under its manifest's name: a package under the apps directory that the root ``pyproject.toml`` does not list as
    a workspace member, or a directory there that an app record says this workspace built (an app with a manifest
    and no package, such as a wrapped server). Every app the template came with is a member, or has neither a
    package nor a record, so none counts, whatever flags its row carries. Neither does an app the workspace
    installed from someone else's repository (its record's origin says so), nor anything shown in a frame: a
    frame's own row (a new app's mock, or a preview of a change) belongs to no package, and a new app's manifest
    declares it ``internal`` until the real app takes its sketch's place. So an app counts from the moment its user
    can open it as itself.

    Raises AppManifestError when the registry, the root ``pyproject.toml`` or an app record cannot be read.
    """
    return _user_app_names(repo_root, registry, frozenset({AppOrigin.LOCAL}))


def has_user_app(repo_root: Path, registry: Path) -> bool:
    """Whether the registry at ``registry`` holds an app that is the user's own in the workspace at ``repo_root``:
    one they built (``user_built_app_names``), or one installed from someone else's repository (its record's
    origin says so), which counts by the same rule, from the moment its user can open it. An app the template
    came with never counts.

    Raises AppManifestError when the registry, the root ``pyproject.toml`` or an app record cannot be read.
    """
    return bool(_user_app_names(repo_root, registry, frozenset(AppOrigin)))
