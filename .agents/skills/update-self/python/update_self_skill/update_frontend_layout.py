"""The frontend bundles a tree builds, read off its npm workspace.

Nothing here names an app or a library: each package of ``system/package.json``'s
workspaces that has a ``build`` script is a frontend, its stamping ``postbuild`` says where
its bundle goes, and the workspace packages it depends on are the libraries it compiles in.
An app or a library a release or a pass adds is picked up from the tree it lands in. The
workspace itself is read by ``npm_workspace.py``, the copy of app_manifest's own reader.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

from update_self_skill.npm_workspace import (
    NPM_ROOT_MANIFEST,
    read_build_stamp,
    read_npm_workspace,
    workspace_dependencies,
)
from update_self_skill.update_layout import APPS_DIR, NPM_LOCKFILE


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
    ``postbuild`` that writes no stamp this reader can parse, a manifest it cannot
    read, or a bundle that shares its app's name with another (the apply keys its
    stamps and copies by that name). Their bundles can be neither verified nor copied,
    so their presence makes the apply build live.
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


def _app_of(package_dir: str) -> str:
    """The ``system/apps/<app>`` directory name that holds a package, else its own name."""
    parts = package_dir.split("/")
    apps_parts = APPS_DIR.split("/")
    if parts[: len(apps_parts)] == apps_parts and len(parts) > len(apps_parts):
        return parts[len(apps_parts)]
    return parts[-1]


def _located_bundle(package_dir: str, postbuild: str) -> FrontendBundle | None:
    stamp = read_build_stamp(postbuild)
    if stamp is None:
        return None
    static_dir = os.path.normpath(
        os.path.join(package_dir, os.path.dirname(stamp.stamp_path))
    )
    return FrontendBundle(
        app=_app_of(package_dir),
        frontend_dir=package_dir,
        static_dir=Path(static_dir).as_posix(),
        stamped_paths=stamp.paths,
    )


def read_frontend_layout(repo_root: Path) -> FrontendLayout:
    """The frontend layout of the tree at ``repo_root``. Never raises: an apply and a
    rollback read it from whatever tree they hold, and an unreadable package counts as
    one whose bundle cannot be found (the npm root's, as every package under it)."""
    workspace = read_npm_workspace(repo_root)
    if workspace is None:
        return _NO_NPM_WORKSPACE
    bundles: list[FrontendBundle] = []
    unlocated: list[str] = list(workspace.unreadable)
    for package in workspace.packages:
        if "build" not in package.scripts:
            continue
        bundle = _located_bundle(
            package.directory, package.scripts.get("postbuild", "")
        )
        if bundle is None:
            unlocated.append(package.directory)
        else:
            bundles.append(bundle)
    apps = [bundle.app for bundle in bundles]
    shared = {bundle for bundle in bundles if apps.count(bundle.app) > 1}
    unlocated.extend(bundle.frontend_dir for bundle in bundles if bundle in shared)
    bundles = [bundle for bundle in bundles if bundle not in shared]
    builds = {bundle.frontend_dir for bundle in bundles} | set(unlocated)
    reached = workspace_dependencies(workspace.packages)
    libraries = {
        library for build in builds for library in reached.get(build, ())
    } - builds
    return FrontendLayout(
        is_npm_workspace=True,
        bundles=tuple(bundles),
        unlocated=tuple(unlocated),
        library_dirs=tuple(sorted(libraries)),
    )
