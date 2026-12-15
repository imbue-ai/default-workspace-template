"""The frontend bundles a tree builds, read off its npm workspace.

Nothing here names an app or a library: each package of ``system/package.json``'s
workspaces that has a ``build`` script is a frontend, its stamping ``postbuild`` says where
its bundle goes, and the workspace packages it depends on are the libraries it compiles in.
An app or a library a release or a pass adds is picked up from the tree it lands in.
app_manifest's ``workspace_graph.py`` reads the same workspace; update-self cannot import
it, since it runs from a staged copy with no dependencies.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import NamedTuple

from update_self_skill.update_layout import (
    APPS_DIR,
    NPM_LOCKFILE,
    NPM_ROOT_DIR,
    NPM_ROOT_MANIFEST,
    STAMPING_POSTBUILD_PATTERN,
)


class FrontendBundle(NamedTuple):
    """One frontend's build: its sources, the bundle its backend serves, and the trees its
    ``postbuild`` stamps into that bundle (relative to ``frontend_dir``)."""

    app: str
    frontend_dir: str
    static_dir: str
    stamped_paths: tuple[str, ...]

    @property
    def snapshot_name(self) -> str:
        """The name of its pre-apply copy."""
        return f"{self.app}_bundle"


class FrontendLayout(NamedTuple):
    """What one tree's frontend build reads and writes.

    ``unlocated`` holds the packages with a ``build`` whose bundle cannot be found: a
    ``postbuild`` that writes no stamp this reader can parse, or a manifest it cannot
    read. Their bundles can be neither verified nor copied, so their presence makes the
    apply build live.
    """

    is_npm_workspace: bool
    bundles: tuple[FrontendBundle, ...]
    unlocated: tuple[str, ...]
    library_dirs: tuple[str, ...]

    @property
    def source_dirs(self) -> tuple[str, ...]:
        """Every directory whose change re-emits a bundle: each frontend and the libraries
        they compile in."""
        return (
            *(bundle.frontend_dir for bundle in self.bundles),
            *self.unlocated,
            *self.library_dirs,
        )

    @property
    def manifest_paths(self) -> frozenset[str]:
        """The manifests whose change means the frontends' dependencies moved (an ``npm ci``)."""
        return frozenset(
            {
                NPM_ROOT_MANIFEST,
                NPM_LOCKFILE,
                *(f"{directory}/package.json" for directory in self.source_dirs),
            }
        )


_NO_NPM_WORKSPACE = FrontendLayout(
    is_npm_workspace=False, bundles=(), unlocated=(), library_dirs=()
)


def _read_json_object(path: Path) -> dict[str, object] | None:
    try:
        loaded = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _table(value: object) -> dict[str, object]:
    return (
        {str(key): item for key, item in value.items()}
        if isinstance(value, dict)
        else {}
    )


def _app_of(package_dir: str) -> str:
    """The ``system/apps/<app>`` directory name that holds a package, else its own name."""
    parts = package_dir.split("/")
    apps_parts = APPS_DIR.split("/")
    if parts[: len(apps_parts)] == apps_parts and len(parts) > len(apps_parts):
        return parts[len(apps_parts)]
    return parts[-1]


def _located_bundle(package_dir: str, postbuild: object) -> FrontendBundle | None:
    if not isinstance(postbuild, str):
        return None
    match = STAMPING_POSTBUILD_PATTERN.search(postbuild)
    if match is None:
        return None
    static_dir = os.path.normpath(
        os.path.join(package_dir, os.path.dirname(match.group("stamp")))
    )
    return FrontendBundle(
        app=_app_of(package_dir),
        frontend_dir=package_dir,
        static_dir=Path(static_dir).as_posix(),
        stamped_paths=tuple(
            ref.removeprefix("HEAD:") for ref in match.group("refs").split()
        ),
    )


def read_frontend_layout(repo_root: Path) -> FrontendLayout:
    """The frontend layout of the tree at ``repo_root``. Never raises: an apply and a
    rollback read it from whatever tree they hold, and an unreadable package counts as
    one whose bundle cannot be found."""
    if not (repo_root / NPM_ROOT_MANIFEST).is_file():
        return _NO_NPM_WORKSPACE
    root_manifest = _read_json_object(repo_root / NPM_ROOT_MANIFEST)
    if root_manifest is None:
        # Which packages build is unknown, so everything under the npm root counts.
        return FrontendLayout(
            is_npm_workspace=True,
            bundles=(),
            unlocated=(NPM_ROOT_DIR,),
            library_dirs=(),
        )
    workspaces = root_manifest.get("workspaces")
    patterns = (
        [pattern for pattern in workspaces if isinstance(pattern, str)]
        if isinstance(workspaces, list)
        else []
    )
    package_dir_by_name: dict[str, str] = {}
    dependencies: dict[str, list[str]] = {}
    bundles: list[FrontendBundle] = []
    unlocated: list[str] = []
    for pattern in patterns:
        for directory in sorted((repo_root / NPM_ROOT_DIR).glob(pattern)):
            if not (directory / "package.json").is_file():
                continue
            package_dir = directory.relative_to(repo_root).as_posix()
            manifest = _read_json_object(directory / "package.json")
            if manifest is None:
                unlocated.append(package_dir)
                continue
            name = manifest.get("name")
            if isinstance(name, str) and name:
                package_dir_by_name[name] = package_dir
            dependencies[package_dir] = [
                *_table(manifest.get("dependencies")),
                *_table(manifest.get("devDependencies")),
            ]
            scripts = _table(manifest.get("scripts"))
            if "build" not in scripts:
                continue
            bundle = _located_bundle(package_dir, scripts.get("postbuild"))
            if bundle is None:
                unlocated.append(package_dir)
            else:
                bundles.append(bundle)
    builds = {bundle.frontend_dir for bundle in bundles} | set(unlocated)
    libraries: set[str] = set()
    frontier = list(builds)
    while frontier:
        for name in dependencies.get(frontier.pop(), ()):
            library = package_dir_by_name.get(name)
            if library is not None and library not in builds | libraries:
                libraries.add(library)
                frontier.append(library)
    return FrontendLayout(
        is_npm_workspace=True,
        bundles=tuple(bundles),
        unlocated=tuple(unlocated),
        library_dirs=tuple(sorted(libraries)),
    )
