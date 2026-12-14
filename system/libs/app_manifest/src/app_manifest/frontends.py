import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from collections.abc import Sequence
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field

from app_manifest.errors import FrontendPreparationError
from app_manifest.workspace_graph import NPM_ROOT
from app_manifest.workspace_graph import npm_consumers
from app_manifest.workspace_graph import read_npm_packages
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel

# What npm writes once an install completes (``npm ci`` deletes it first), recording the tree it installed.
_INSTALLED_LOCKFILE: Final[str] = "node_modules/.package-lock.json"
_LOCKFILE: Final[str] = "package-lock.json"

# The one file of an install npm rewrites in place (on every ``npm install``), so a linked install gets a copy.
_INSTALL_RECORD_NAME: Final[str] = Path(_INSTALLED_LOCKFILE).name

# A package's ``postbuild`` stamps its bundle with the git trees it was built from; this reads the stamp back.
_STAMPING_POSTBUILD_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"git rev-parse (?P<refs>(?:HEAD:\S+\s+)+)>\s*(?P<stamp>\S+/\.source-tree-hash)"
)

# What the npm root's ``prebuild`` writes once it has fetched the mngr assets the bundles embed (the embed contract,
# the service icons) at the pinned mngr commit; the bundles' own stamps do not cover them.
_MNGR_ASSETS_MARKER: Final[str] = "system/vendor/mngr-assets/.commit"

# The directories a test or build run writes into node_modules (vite's and vitest's caches): left out of a
# linked install, so a run in one checkout never writes into a file another checkout's install shares.
_RUN_CACHE_DIRECTORY_PREFIX: Final[str] = ".vite"

_NPM_CI_TIMEOUT_SECONDS: Final[float] = 1200.0
_NPM_BUILD_TIMEOUT_SECONDS: Final[float] = 1200.0
_GIT_TIMEOUT_SECONDS: Final[float] = 60.0


class InstallAction(UpperCaseStrEnum):
    """How the npm workspace came to hold an install of its lockfile."""

    ALREADY_CURRENT = auto()
    LINKED = auto()
    INSTALLED = auto()


class FrontendPreparation(FrozenModel):
    """What ``ensure_frontends`` did to leave the tree's frontends installed and built."""

    install: InstallAction = Field(description="How the install came to match the lockfile")
    linked_from: Path | None = Field(description="The checkout whose install was linked in, when one was")
    rebuilt_packages: tuple[str, ...] = Field(
        description="The npm packages whose bundle was stale, so the build ran; empty when none was"
    )


# Runs one npm command from the npm root; raises FrontendPreparationError when it fails.
NpmRunner = Callable[[Sequence[str], Path, float], None]


def run_npm(argv: Sequence[str], npm_root: Path, timeout_seconds: float) -> None:
    """Raises FrontendPreparationError when the command cannot run, times out, or exits non-zero."""
    try:
        completed = subprocess.run(list(argv), cwd=npm_root, timeout=timeout_seconds, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FrontendPreparationError(f"cannot run {' '.join(argv)} in {npm_root}: {e}") from e
    if completed.returncode != 0:
        raise FrontendPreparationError(f"{' '.join(argv)} failed in {npm_root} (exit {completed.returncode})")


def _read_lockfile_packages(path: Path) -> dict[str, object] | None:
    try:
        packages = json.loads(path.read_text()).get("packages", {})
    except (OSError, ValueError, AttributeError):
        return None
    return packages if isinstance(packages, dict) else None


def is_install_current(installed_lockfile: Path, lockfile: Path) -> bool:
    """Whether the install that wrote ``installed_lockfile`` is a finished install of ``lockfile``: every
    entry it locks is installed at its version and source, and nothing it does not lock is. An optional entry
    may be absent, since npm skips the builds of other platforms."""
    installed = _read_lockfile_packages(installed_lockfile)
    if installed is None:
        return False
    wanted = _read_lockfile_packages(lockfile)
    if wanted is None:
        return False
    for location, entry in wanted.items():
        if "node_modules/" not in location or not isinstance(entry, dict):
            continue
        found = installed.get(location)
        if found is None:
            if entry.get("optional") or entry.get("devOptional"):
                continue
            return False
        if not isinstance(found, dict):
            return False
        if (found.get("version"), found.get("resolved")) != (entry.get("version"), entry.get("resolved")):
            return False
    return all(location in wanted for location in installed if "node_modules/" in location)


def _git(directory: Path, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *arguments],
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FrontendPreparationError(f"cannot run git {' '.join(arguments)} in {directory}: {e}") from e


def _is_any_tracked_file_written_after(package_directory: Path, paths: Sequence[str], moment: float) -> bool:
    """Whether a file git tracks under ``paths`` (relative to ``package_directory``) was written after
    ``moment``: a merge or checkout rewrites each file it changes, so one newer than a stamp changed after it."""
    if not paths:
        return False
    listed = _git(package_directory, ["ls-files", "-z", "--", *paths])
    if listed.returncode != 0:
        return True
    for relative_path in filter(None, listed.stdout.split("\0")):
        try:
            if (package_directory / relative_path).stat().st_mtime > moment:
                return True
        except OSError:
            # A tracked file missing from disk is an uncommitted deletion, which git status reports.
            continue
    return False


def _is_bundle_current(
    package_directory: Path, postbuild: str, assets_fetched_at: float, dependency_directories: Sequence[Path]
) -> bool:
    """Whether the bundle a stamping ``postbuild`` names was built from the trees the checkout holds now: its
    stamp matches them, none of them has uncommitted changes the stamp cannot see, it was stamped after the
    mngr assets it embeds were last fetched, and no tracked file of those trees or of a workspace package it
    builds from that the stamp leaves out (the chat's dictation library) was written since. The stamp names
    the committed trees even when the build ran over uncommitted edits, so an edit reverted after the build
    shows only in the reverted file's newer write."""
    match = _STAMPING_POSTBUILD_PATTERN.search(postbuild)
    if match is None:
        return False
    refs = match.group("refs").split()
    stamp_path = package_directory / match.group("stamp")
    try:
        stamp = stamp_path.read_text().strip()
        stamped_at = stamp_path.stat().st_mtime
    except OSError:
        return False
    if stamped_at < assets_fetched_at:
        return False
    expected = _git(package_directory, ["rev-parse", *refs])
    if expected.returncode != 0 or expected.stdout.strip() != stamp:
        return False
    paths = [ref.removeprefix("HEAD:") for ref in refs]
    stamped_directories = {(package_directory / path).resolve() for path in paths}
    unstamped_paths = [
        os.path.relpath(directory, package_directory)
        for directory in dependency_directories
        if directory.resolve() not in stamped_directories
    ]
    changes = _git(package_directory, ["status", "--porcelain", "--", *paths, *unstamped_paths])
    if changes.returncode != 0 or changes.stdout.strip():
        return False
    return not _is_any_tracked_file_written_after(package_directory, [*paths, *unstamped_paths], stamped_at)


def find_stale_bundles(repo_root: Path) -> tuple[str, ...]:
    """The npm packages with a build whose bundle is missing or was built from other sources than the tree's."""
    try:
        assets_fetched_at = (repo_root / _MNGR_ASSETS_MARKER).stat().st_mtime
    except OSError:
        assets_fetched_at = float("inf")
    packages = read_npm_packages(repo_root)
    consumers_by_directory = npm_consumers(packages)
    stale: list[str] = []
    for package in packages:
        if "build" not in package.scripts:
            continue
        package_directory = repo_root / package.directory
        try:
            scripts = json.loads((package_directory / "package.json").read_text()).get("scripts", {})
        except (OSError, ValueError) as e:
            raise FrontendPreparationError(f"cannot read {package_directory / 'package.json'}: {e}") from e
        postbuild = scripts.get("postbuild") if isinstance(scripts, dict) else None
        dependency_directories = [
            repo_root / directory
            for directory, consumers in consumers_by_directory.items()
            if str(package.directory) in consumers
        ]
        if not isinstance(postbuild, str) or not _is_bundle_current(
            package_directory, postbuild, assets_fetched_at, dependency_directories
        ):
            stale.append(str(package.directory))
    return tuple(stale)


def find_main_checkout(repo_root: Path) -> Path | None:
    """The checkout a git worktree was made from, or None for that checkout itself (or no git at all)."""
    completed = _git(repo_root, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if completed.returncode != 0:
        return None
    common_dir = Path(completed.stdout.strip())
    if common_dir.name != ".git":
        return None
    main_checkout = common_dir.parent.resolve()
    return None if main_checkout == repo_root.resolve() else main_checkout


def _node_modules_directories(npm_root: Path, repo_root: Path) -> list[Path]:
    """The npm root's node_modules and each workspace package's, relative to the npm root."""
    package_directories = [repo_root / package.directory for package in read_npm_packages(repo_root)]
    return [
        Path("node_modules"),
        *(directory.relative_to(npm_root) / "node_modules" for directory in package_directories),
    ]


def _link_tree(source: Path, target: Path) -> None:
    """Recreate ``source`` at ``target`` with every file hard-linked (npm's record of the install copied) and
    every symlink copied as written, leaving out run caches."""
    target.mkdir(parents=True)
    with os.scandir(source) as entries:
        for entry in entries:
            source_path = Path(entry.path)
            target_path = target / entry.name
            if entry.is_symlink():
                os.symlink(os.readlink(source_path), target_path)
            elif entry.is_dir(follow_symlinks=False):
                if entry.name.startswith(_RUN_CACHE_DIRECTORY_PREFIX):
                    continue
                _link_tree(source_path, target_path)
            elif entry.name == _INSTALL_RECORD_NAME:
                shutil.copy2(source_path, target_path)
            else:
                os.link(source_path, target_path)


def link_install_from(source_repo_root: Path, repo_root: Path) -> bool:
    """Hard-link ``source_repo_root``'s npm install into ``repo_root`` when it is a finished install of
    ``repo_root``'s lockfile; whether it did. npm replaces an install's files rather than writing into them,
    so neither checkout's later ``npm ci`` touches the other's; the one it rewrites in place, its record of the
    install, is copied, so an ``npm install`` in either leaves the other's record alone. A link that fails
    part-way (another filesystem, say) is removed again."""
    source_npm_root = source_repo_root / NPM_ROOT
    npm_root = repo_root / NPM_ROOT
    if not is_install_current(source_npm_root / _INSTALLED_LOCKFILE, npm_root / _LOCKFILE):
        return False
    directories = [
        directory
        for directory in _node_modules_directories(source_npm_root, source_repo_root)
        if (source_npm_root / directory).is_dir()
    ]
    # Every node_modules this tree's own install may have left goes, as under ``npm ci``: a nested one the source
    # has none of would otherwise shadow the linked packages hoisted above it.
    for directory in dict.fromkeys([*directories, *_node_modules_directories(npm_root, repo_root)]):
        shutil.rmtree(npm_root / directory, ignore_errors=True)
    try:
        for directory in directories:
            _link_tree(source_npm_root / directory, npm_root / directory)
    except OSError as e:
        logger.warning("Could not link the install from {} ({}); installing instead", source_repo_root, e)
        for directory in directories:
            shutil.rmtree(npm_root / directory, ignore_errors=True)
        return False
    return True


def ensure_frontends(repo_root: Path, run_npm_command: NpmRunner = run_npm) -> FrontendPreparation:
    """Leave the tree's npm workspace installed from its lockfile and every bundle built from its sources,
    doing only what is out of date: an install that is current is kept; one that is not is linked from the
    checkout this worktree was made from when that one's install matches the lockfile, and otherwise
    ``npm ci`` runs; the mngr assets are fetched when the pin moved; the build runs when any bundle is stale.
    Raises FrontendPreparationError when a step fails."""
    npm_root = repo_root / NPM_ROOT
    linked_from: Path | None = None
    if is_install_current(npm_root / _INSTALLED_LOCKFILE, npm_root / _LOCKFILE):
        install = InstallAction.ALREADY_CURRENT
    else:
        main_checkout = find_main_checkout(repo_root)
        if main_checkout is not None and link_install_from(main_checkout, repo_root):
            install = InstallAction.LINKED
            linked_from = main_checkout
        else:
            run_npm_command(("npm", "ci"), npm_root, _NPM_CI_TIMEOUT_SECONDS)
            install = InstallAction.INSTALLED
    # The fetch of the mngr assets the bundles embed: a no-op unless the mngr pin moved since the last one.
    run_npm_command(("npm", "run", "prebuild"), npm_root, _NPM_BUILD_TIMEOUT_SECONDS)
    stale = find_stale_bundles(repo_root)
    if stale:
        run_npm_command(("npm", "run", "build"), npm_root, _NPM_BUILD_TIMEOUT_SECONDS)
    return FrontendPreparation(install=install, linked_from=linked_from, rebuilt_packages=stale)
