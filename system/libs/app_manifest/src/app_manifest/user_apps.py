"""Which of the apps a workspace holds are its user's: the ones built in it, and the ones installed from someone
else's repository, as opposed to the ones the template came with."""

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


def _user_built_app_directories(repo_root: Path) -> tuple[str, ...]:
    """The directories under the apps directory that hold an app this workspace's user built, relative to the repo
    root: each package the root ``pyproject.toml`` does not list, and each directory an app record says this
    workspace built, which is how an app with a manifest and no package (a wrapped server) is known. A directory
    whose record says it was installed is someone else's app, changed here or not."""
    records = load_all_records(repo_root)
    installed_directories = {
        app_directory_prefix(record) for record in records if record.origin is AppOrigin.INSTALLED
    }
    user_packages = [
        directory
        for directory in read_user_packages(repo_root, read_python_members(repo_root))
        if PurePosixPath(directory).parent.as_posix() == _APPS_DIRECTORY
    ]
    built_here = [app_directory_prefix(record) for record in records if record.origin is AppOrigin.LOCAL]
    return tuple(
        directory
        for directory in dict.fromkeys((*user_packages, *built_here))
        if directory not in installed_directories
    )


def _user_built_app_names(repo_root: Path) -> Iterator[AppName]:
    """The name each app the user built registers under: its manifest's. A directory with no manifest is not an
    app, and one whose manifest does not load (logged) cannot have registered."""
    for directory in _user_built_app_directories(repo_root):
        manifest_path = repo_root / directory / MANIFEST_FILENAME
        if not manifest_path.is_file():
            continue
        try:
            manifest = load_manifest(manifest_path, repo_root=repo_root)
        except ManifestLoadError as e:
            logger.warning("Not counting {} as a built app, because its manifest does not load: {}", directory, e)
            continue
        yield manifest.name


def _read_openable_app_names(registry: Path) -> set[AppName]:
    """The apps the registry at ``registry`` holds that a person can open, by name: the rows that are neither
    ``system`` nor ``internal``."""
    return {row.name for row in read_registry(registry) if not row.system and not row.internal}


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
    openable_names = _read_openable_app_names(registry)
    if not openable_names:
        return ()
    return tuple(sorted({name for name in _user_built_app_names(repo_root) if name in openable_names}))


def has_user_app(repo_root: Path, registry: Path) -> bool:
    """Whether the registry at ``registry`` holds an app of the user's own in the workspace at ``repo_root``: one
    they built (``user_built_app_names``), or one installed from someone else's repository.

    An installed app is one whose record's origin says so, and it counts as a built one does, from the moment its
    user can open it: while the registry holds a row under the name its record keeps, which is its manifest's,
    that is neither ``system`` nor ``internal``.

    Raises AppManifestError when the registry, the root ``pyproject.toml`` or an app record cannot be read.
    """
    openable_names = _read_openable_app_names(registry)
    if not openable_names:
        return False
    is_installed_app_openable = any(
        record.name in openable_names for record in load_all_records(repo_root) if record.origin is AppOrigin.INSTALLED
    )
    return is_installed_app_openable or any(name in openable_names for name in _user_built_app_names(repo_root))
