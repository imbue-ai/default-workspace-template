"""The npm workspace the frontends are built in: its packages, what each depends on, the
stamp each build writes into its bundle, and whether an install matches the lockfile.

Standard library only, and kept byte-identical at two paths:

    system/libs/app_manifest/src/app_manifest/npm_workspace.py
    .agents/skills/update-self/python/update_self_skill/npm_workspace.py

``update-self`` stages its own skill directory from the release it updates to and runs it
with no venv, so it cannot import app_manifest; the second copy travels with the skill.
``system/scripts/update_self_mirrors_sync_test.py`` fails if the two differ; edit one and
copy it over the other. Nothing here raises on a tree it cannot read: an update's rollback
reads whatever tree it holds, so each caller decides what an unreadable package means.
"""

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

NPM_ROOT = "system"

NPM_ROOT_MANIFEST = f"{NPM_ROOT}/package.json"

LOCKFILE_NAME = "package-lock.json"

# What npm writes once an install completes (``npm ci`` deletes it first), recording the
# tree it installed; relative to the npm root.
INSTALLED_LOCKFILE = "node_modules/.package-lock.json"

# A stamping ``postbuild``: ``git rev-parse HEAD:<path>... > <dir>/.source-tree-hash``.
_STAMPING_POSTBUILD_PATTERN = re.compile(
    r"git rev-parse (?P<refs>(?:HEAD:\S+\s+)+)>\s*(?P<stamp>\S+/\.source-tree-hash)"
)


class BuildStamp(NamedTuple):
    """What a stamping ``postbuild`` writes: the hashes of ``paths`` into ``stamp_path``,
    both relative to the package's directory."""

    paths: tuple[str, ...]
    stamp_path: str


class NpmWorkspacePackage(NamedTuple):
    """A package of the npm workspace; ``directory`` is relative to the repo root."""

    directory: str
    name: str
    dependencies: tuple[str, ...]
    scripts: dict[str, str]


class NpmWorkspace(NamedTuple):
    """The packages ``system/package.json``'s workspaces name, and the directories whose
    ``package.json`` could not be read (``NPM_ROOT`` itself when the root's could not)."""

    packages: tuple[NpmWorkspacePackage, ...]
    unreadable: tuple[str, ...]


def read_build_stamp(postbuild: str) -> BuildStamp | None:
    """The stamp a ``postbuild`` writes, or None for one that writes no stamp."""
    match = _STAMPING_POSTBUILD_PATTERN.search(postbuild)
    if match is None:
        return None
    return BuildStamp(
        paths=tuple(ref.removeprefix("HEAD:") for ref in match.group("refs").split()),
        stamp_path=match.group("stamp"),
    )


def _read_json_object(path: Path) -> dict[str, object] | None:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _table(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items()}


def read_npm_workspace(repo_root: Path) -> NpmWorkspace | None:
    """The tree's npm workspace, or None for a tree without ``system/package.json``. A
    package whose ``package.json`` names no package is not one, as npm has it."""
    if not (repo_root / NPM_ROOT_MANIFEST).is_file():
        return None
    root_manifest = _read_json_object(repo_root / NPM_ROOT_MANIFEST)
    if root_manifest is None:
        return NpmWorkspace(packages=(), unreadable=(NPM_ROOT,))
    workspaces = root_manifest.get("workspaces")
    patterns = workspaces if isinstance(workspaces, list) else []
    packages: list[NpmWorkspacePackage] = []
    unreadable: list[str] = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            continue
        for directory in sorted((repo_root / NPM_ROOT).glob(pattern)):
            if not (directory / "package.json").is_file():
                continue
            relative = directory.relative_to(repo_root).as_posix()
            manifest = _read_json_object(directory / "package.json")
            if manifest is None:
                unreadable.append(relative)
                continue
            name = manifest.get("name")
            if not isinstance(name, str) or not name:
                continue
            commands: dict[str, str] = {}
            for key, command in _table(manifest.get("scripts")).items():
                if isinstance(command, str):
                    commands[key] = command
            packages.append(
                NpmWorkspacePackage(
                    directory=relative,
                    name=name,
                    dependencies=(
                        *_table(manifest.get("dependencies")),
                        *_table(manifest.get("devDependencies")),
                    ),
                    scripts=commands,
                )
            )
    return NpmWorkspace(packages=tuple(packages), unreadable=tuple(unreadable))


def workspace_dependencies(
    packages: Sequence[NpmWorkspacePackage],
) -> dict[str, tuple[str, ...]]:
    """Each package directory's workspace dependencies: the packages it depends on,
    directly or through another package, by directory."""
    directory_by_name = {package.name: package.directory for package in packages}
    direct: dict[str, list[str]] = {}
    for package in packages:
        known = [name for name in package.dependencies if name in directory_by_name]
        direct[package.directory] = [directory_by_name[name] for name in known]
    reached_by_directory: dict[str, tuple[str, ...]] = {}
    for directory in direct:
        reached: set[str] = set()
        frontier = list(direct[directory])
        while frontier:
            current = frontier.pop()
            if current in reached or current == directory:
                continue
            reached.add(current)
            frontier.extend(direct.get(current, ()))
        reached_by_directory[directory] = tuple(sorted(reached))
    return reached_by_directory


def workspace_consumers(
    packages: Sequence[NpmWorkspacePackage],
) -> dict[str, tuple[str, ...]]:
    """Each package directory's consumers: the packages that depend on it, directly or
    through another package, by directory."""
    dependencies = workspace_dependencies(packages)
    consumers: dict[str, list[str]] = {directory: [] for directory in dependencies}
    for consumer, reached in dependencies.items():
        for directory in reached:
            consumers[directory].append(consumer)
    return {directory: tuple(sorted(found)) for directory, found in consumers.items()}


def _read_lockfile_packages(path: Path) -> dict[str, object] | None:
    lockfile = _read_json_object(path)
    if lockfile is None:
        return None
    packages = lockfile.get("packages", {})
    return _table(packages) if isinstance(packages, dict) else None


def _locked_identity(entry: dict[str, object]) -> tuple[object, object]:
    return entry.get("version"), entry.get("resolved")


def is_install_current(installed_lockfile: Path, lockfile: Path) -> bool:
    """Whether the install that wrote ``installed_lockfile`` is a finished install of
    ``lockfile``: every entry it locks is installed at its version and source, and nothing
    it does not lock is. An optional entry may be absent, since npm skips the builds of
    other platforms. A missing or unreadable lockfile has no install that matches it."""
    installed = _read_lockfile_packages(installed_lockfile)
    if installed is None:
        return False
    wanted = _read_lockfile_packages(lockfile)
    if wanted is None:
        return False
    for location, wanted_entry in wanted.items():
        if "node_modules/" not in location or not isinstance(wanted_entry, dict):
            continue
        entry = _table(wanted_entry)
        found = installed.get(location)
        if found is None:
            if entry.get("optional") or entry.get("devOptional"):
                continue
            return False
        if not isinstance(found, dict):
            return False
        if _locked_identity(_table(found)) != _locked_identity(entry):
            return False
    for location in installed:
        if "node_modules/" in location and location not in wanted:
            return False
    return True
