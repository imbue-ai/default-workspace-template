"""Which test suites a set of changed paths calls for, and the commands that run them.

Selection reads only what the workspace declares: a changed path inside a package or skill
runs that unit's suite, plus the suites of the packages (workspace members and user packages) that depend on it
(``pyproject.toml``), the npm packages that depend on it (``package.json``), and the apps that
reference it (``[[references]]``, in a built-in app's manifest or a user app's record); a package
the root project depends on also runs the full root suite, the root project's own tests. A
supervisord block runs the app whose program it holds and the check that every block names its
OOM band. A user app's record, and the link to a skill it carries, run that app. A user app
that is no Python project (a wrapped server with no ``pyproject.toml``) has no suite: a change
to it runs the tests of what it references and the always-run set. ``uv.lock`` selects the
members that depend on what it upgraded. A change inside the frontend of an app with its own
pytest root runs only the app's tests marked ``browser`` or ``frontend``; any other app runs
whole. A small always-run set guards the repo-wide
invariants any edit can break; agent prose outside every skill, and the other markdown the
always-run prose checks read, selects only that set and the apps that reference it. Any other
path belongs to no declared unit, so it runs the full root suite.
"""

import json
import shlex
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set
from enum import auto
from pathlib import Path
from pathlib import PurePosixPath
from typing import Final

from loguru import logger
from pydantic import Field

from app_manifest.errors import ScopeComputationError
from app_manifest.errors import SuiteSelectionError
from app_manifest.manifest import app_package_directory
from app_manifest.primitives import RepoRelativePath
from app_manifest.primitives import is_path_covered_by
from app_manifest.registry import SHELL_MODULE_PATHS
from app_manifest.scope import LOCKFILE
from app_manifest.scope import LoadedManifest
from app_manifest.scope import PassScope
from app_manifest.scope import find_wiring_sections
from app_manifest.scope import list_changed_files
from app_manifest.scope import list_tracked_files
from app_manifest.scope import list_uncommitted_paths
from app_manifest.scope import list_user_app_files
from app_manifest.scope import load_app_manifests
from app_manifest.scope import match_referencing_manifests
from app_manifest.scope import read_file_at_revision
from app_manifest.scope import resolve_commit
from app_manifest.workspace_graph import LockfileChange
from app_manifest.workspace_graph import NPM_ROOT
from app_manifest.workspace_graph import NPM_ROOT_MANIFEST
from app_manifest.workspace_graph import NpmPackage
from app_manifest.workspace_graph import PythonMember
from app_manifest.workspace_graph import ROOT_DIRECTORY
from app_manifest.workspace_graph import classify_lockfile_change
from app_manifest.workspace_graph import npm_consumers
from app_manifest.workspace_graph import package_import_names
from app_manifest.workspace_graph import python_consumers
from app_manifest.workspace_graph import read_coverage_measured_units
from app_manifest.workspace_graph import read_npm_packages
from app_manifest.workspace_graph import read_own_root_units
from app_manifest.workspace_graph import read_python_members
from app_manifest.workspace_graph import read_root_dependencies
from app_manifest.workspace_graph import read_root_ignored_directories
from app_manifest.workspace_graph import read_user_package_members
from app_manifest.workspace_graph import read_user_packages
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure

_APPS_DIRECTORY: Final[str] = "system/apps"
_PACKAGE_PARENT_DIRECTORIES: Final[tuple[str, ...]] = (
    "system/libs",
    "system/services",
    _APPS_DIRECTORY,
)
_SKILLS_DIRECTORY: Final[str] = ".agents/skills"
_PYTHON_PROJECT_FILE: Final[str] = "pyproject.toml"
# Agent prose, which only the always-run prose checks and the apps referencing it read.
_AGENT_PROSE_DIRECTORY: Final[str] = ".agents"

# Root files every root-collected test reads: the pytest and workspace configuration.
_ROOT_CONFIG_FILES: Final[frozenset[str]] = frozenset({"pyproject.toml", "conftest.py"})
# ``system/*.py``: the repo-wide invariants, part of the always-run set.
_GUARD_DIRECTORY: Final[str] = "system"
_SUPERVISORD_CONF: Final[str] = "system/supervisord.conf"
_SUPERVISORD_DROPIN_DIRECTORY: Final[str] = "system/supervisord.conf.d"
# The checks outside the always-run set that read every real supervisord program block.
_WIRING_GUARDS: Final[tuple[str, ...]] = ("system/services/oom_priority/bin/oom_tag_service_test.py",)
# The cross-cutting checks run beside system/*.py for every change: the system/scripts guards,
# and the checks that read every skill's prose, which a change to any one skill can break.
ALWAYS_RUN_GUARDS: Final[tuple[str, ...]] = (
    ".agents/shared/scripts/agents_shared/test_skill_mngr_references.py",
    ".agents/skills/launch-task/python/launch_task_skill/dispatch_contract_test.py",
    "system/scripts/agent_hook_wiring_test.py",
    "system/scripts/agent_guard_tool_scope_test.py",
    "system/scripts/provision_guard_test.py",
    "system/scripts/update_self_mirrors_sync_test.py",
    "system/scripts/claude_memory_settings_test.py",
)

# The guard that checks the commands Imbue Studio runs here against the app's workspace command
# contract, and the paths whose change can break one of those commands or a path the app checks
# for. Unlike the rest of system/*.py it runs only when a change touches one of them or a package
# one of them depends on; the guard itself checks that every path the contract names is covered here.
STUDIO_COMMAND_CONTRACT_GUARD: Final[str] = "system/test_studio_command_contract.py"
STUDIO_COMMAND_CONTRACT_PATHS: Final[tuple[str, ...]] = (
    STUDIO_COMMAND_CONTRACT_GUARD,
    "system/scripts",
    ".agents/skills/update-self",
    ".agents/skills/assist/SKILL.md",
    ".agents/skills/install-app/SKILL.md",
    "system/libs/workspace_layout",
    "system/libs/app_install",
    "system/libs/routines/with_agent_env.sh",
    "system/services/share_gateway",
    "system/services/host_backup",
    # background_tasks.py and collect_bug_report_diagnostics.py put these on sys.path rather than
    # depending on them.
    "system/libs/chat_background_tasks",
    "system/libs/supervisord_client",
    # What the guard itself imports.
    "system/entry_points_testing.py",
    "system/libs/app_manifest",
    "pyproject.toml",
    "uv.lock",
)

# The npm workspace root, and the files there that every package's build and checks read.
_NPM_ROOT_CONFIG_FILES: Final[frozenset[str]] = frozenset(
    {
        NPM_ROOT_MANIFEST,
        "system/package-lock.json",
        "system/eslint.config.js",
        "system/tsconfig.base.json",
        "system/.prettierrc",
        # The npm root's prebuild and pretest, and what they source: every bundle compiles
        # in the assets they fetch.
        "system/scripts/fetch_mngr_assets.sh",
        "system/scripts/_mngr_git_auth.sh",
    }
)
_NPM_CHECK_SCRIPTS: Final[tuple[str, ...]] = ("test", "lint", "format:check")
_NPM_TYPECHECK_SCRIPT: Final[str] = "typecheck"
_NPM_BUILD_SCRIPT: Final[str] = "build"

# An own-root suite whose type check runs as its own command rather than inside pytest, so
# ty's memory peak and pytest's do not stack: the suite path, and the ratchet test to deselect.
_SPLIT_TYPE_CHECKS: Final[Mapping[str, str]] = {
    "system/apps/chat": "imbue/chat/test_ratchets.py::test_no_type_errors",
}
_ALL_MARKERS_EXPRESSION: Final[str] = ""
# The pytest markers the selection runs by: a test that drives a browser against the built
# bundles, and one that reads an app's frontend source.
_BROWSER_MARKER: Final[str] = "browser"
_FRONTEND_MARKERS_EXPRESSION: Final[str] = "browser or frontend"
# A run of only some of a coverage-measured suite's tests would fail its coverage floor, which
# only the whole suite can reach.
_NO_COVERAGE_FLAG: Final[str] = "--no-cov"
# Every ``uv run`` the gate prints runs its tool from the venv as it is, so running the gate
# never relocks the workspace or syncs its root environment.
_UV_RUN: Final[tuple[str, ...]] = ("uv", "run", "--no-sync")
# The one sync the gate prints: a user package's own venv, filled from its own lock (which
# ``--locked`` refuses to rewrite) before the package's first command, since a worker's
# checkout links that venv and leaves it empty.
_PACKAGE_SYNC: Final[tuple[str, ...]] = ("uv", "sync", "--locked", "--project")

# Where a markdown file is agent-run prose rather than documentation: mirrors the update-self
# change classes (``.agents/skills/update-self/python/update_self_skill/update_classification.py``).
_RUNTIME_PREFIXES: Final[tuple[str, ...]] = (
    ".agents/",
    "system/scripts/",
    "system/libs/",
    "system/services/",
    "system/apps/",
)
_MARKDOWN_SUFFIX: Final[str] = ".md"
# The markdown the always-run live-prose checks read (``_live_prose_files`` in
# ``system/test_meta_ratchets.py``), which is therefore never documentation that selects nothing.
_GUARDED_PROSE_ROOT_FILES: Final[frozenset[str]] = frozenset({"README.md", "AGENTS.md", "CLAUDE.md"})
_GUARDED_PROSE_DIRECTORIES: Final[tuple[str, ...]] = (".agents/", "docs/", "data/")
_UNGUARDED_PROSE_PARTS: Final[frozenset[str]] = frozenset({"changelog", "blueprint", "specs", "vendor"})
# How many of a command's reasons its comment line spells out before summarizing the rest.
_MAX_REASONS_SHOWN: Final[int] = 3


class ChangedPathClass(LowerCaseStrEnum):
    """Why a changed path selected what it did."""

    PACKAGE = auto()
    SKILL = auto()
    TEST_FILE = auto()
    GUARD = auto()
    LOCKFILE = auto()
    FRONTEND_PACKAGE = auto()
    MANIFEST_REFERENCE = auto()
    WIRING = auto()
    USER_APP_FILE = auto()
    ROOT_CONFIG = auto()
    DOCS = auto()
    UNOWNED = auto()


class MarkerScope(LowerCaseStrEnum):
    """Which of an own-root suite's tests a request runs, by marker."""

    DEFAULT = auto()
    EVERYTHING = auto()
    FRONTEND = auto()


class SuiteKind(LowerCaseStrEnum):
    """What a selected command does."""

    FRONTEND_BUILD = auto()
    FRONTEND_CHECK = auto()
    PACKAGE_SYNC = auto()
    ALWAYS_RUN = auto()
    FULL_ROOT = auto()
    PYTEST = auto()
    TYPE_CHECK = auto()
    IMPORT_CHECK = auto()


class SelectionReason(FrozenModel):
    """One changed path's part in selecting a command."""

    path: RepoRelativePath = Field(description="The changed path")
    path_class: ChangedPathClass = Field(description="How that path was classified")
    detail: NonEmptyStr = Field(description="How the path reaches the command, in a few words")


class SuiteCommand(FrozenModel):
    """One command to run, from its working directory, and the changed paths that call for it."""

    kind: SuiteKind = Field(description="What the command does")
    working_directory: NonEmptyStr = Field(description="Repo-root-relative; '.' for the root")
    argv: tuple[str, ...] = Field(description="The command and its arguments; '-m' may take an empty expression")
    reasons: tuple[SelectionReason, ...] = Field(description="Why it was selected")


class ClassifiedPath(FrozenModel):
    """A changed path and every class it fell into."""

    path: RepoRelativePath = Field(description="The changed path")
    classes: tuple[ChangedPathClass, ...] = Field(description="Its classes")


class SuiteSelection(FrozenModel):
    """The commands a set of changed paths calls for, in the order to run them."""

    commands: tuple[SuiteCommand, ...] = Field(description="What to run, in order")
    paths: tuple[ClassifiedPath, ...] = Field(description="Every changed path and its classes")
    is_full_root: bool = Field(description="Whether the full root suite replaces the root-collected commands")
    notes: tuple[str, ...] = Field(description="Anything the selection could not settle, for the reader")


class CreationReach(FrozenModel):
    """Changed paths that select only the suites of some creations: the lead's work a harden pass
    merged in, whose effect on the pass's creations no suite has yet checked together with the
    pass's own work, and whose other suites are not the pass's to run."""

    paths: tuple[RepoRelativePath, ...] = Field(description="The changed paths")
    lockfile_texts: tuple[str, str] | None = Field(
        description="uv.lock before and after those changes, when they could be read"
    )
    creation_directories: tuple[RepoRelativePath, ...] = Field(
        description="The creations' own directories; only a suite or npm package beneath one runs"
    )


class RepoLayout(FrozenModel):
    """Everything the selection reads off the tree, read once."""

    repo_root: Path = Field(description="The absolute repo root")
    tracked_files: frozenset[str] = Field(description="Every file git tracks")
    test_files: tuple[str, ...] = Field(description="Every tracked test file some suite collects, in path order")
    own_root_units: tuple[str, ...] = Field(
        description="Suites with their own pytest configuration, and every user package (a "
        "standalone project run from its own directory and venv)"
    )
    coverage_measured_units: frozenset[str] = Field(
        description="The own-root suites whose pytest configuration measures coverage"
    )
    python_members: tuple[PythonMember, ...] = Field(description="The uv workspace members")
    user_package_members: tuple[PythonMember, ...] = Field(
        description="The user packages, which consume what they depend on by path like members do"
    )
    root_dependent_members: frozenset[str] = Field(
        description="The member directories the root project depends on directly"
    )
    npm_packages: tuple[NpmPackage, ...] = Field(description="The npm workspace packages")
    manifests: tuple[LoadedManifest, ...] = Field(description="The app manifests that load")
    wiring_owners: Mapping[str, tuple[str, ...]] = Field(
        description="Each supervisord config file and the app directories with blocks in it"
    )
    user_app_files: Mapping[str, str] = Field(
        description="Each user app's record and each link to a skill one carries, with that app's directory"
    )
    has_shell_modules: bool = Field(
        description="Whether the tree holds the shell's built modules that every app's pages import"
    )


class _PytestRequest(FrozenModel):
    """A suite, or one of its files, that a changed path calls for."""

    root: str = Field(description="The pytest root the command runs from")
    group: str = Field(description="The unit the files belong to; one command per group")
    test_files: tuple[str, ...] | None = Field(description="The files to run; None for the group's whole suite")
    marker_scope: MarkerScope = Field(
        description="Which of a whole own-root suite's tests run: its default run, every test, "
        "or only those marked browser or frontend"
    )
    reason: SelectionReason = Field(description="Why")


class _FrontendRequest(FrozenModel):
    """An npm package whose checks a changed path calls for."""

    package_directory: str = Field(description="The npm package")
    reason: SelectionReason = Field(description="Why")


class _ImportRequest(FrozenModel):
    """A changed Python package with no tests of its own, whose modules must still import."""

    unit: str = Field(description="The package directory")
    root: str = Field(description="Where its environment is: its own directory or the root")
    modules: tuple[str, ...] = Field(description="Its top-level modules")
    reason: SelectionReason = Field(description="Why")


class _PathOutcome(FrozenModel):
    """What one changed path selects; the empty outcome selects nothing."""

    classes: tuple[ChangedPathClass, ...] = Field(default=(), description="Its classes")
    pytest_requests: tuple[_PytestRequest, ...] = Field(default=(), description="The pytest runs it calls for")
    frontend_requests: tuple[_FrontendRequest, ...] = Field(default=(), description="The npm checks it calls for")
    import_requests: tuple[_ImportRequest, ...] = Field(default=(), description="The import checks it calls for")
    is_full_root: bool = Field(default=False, description="Whether it brings in the full root suite")
    is_root_dependency: bool = Field(
        default=False,
        description="Whether the root project depends on what it changed: its own configuration, a "
        "package, directly or through a member, or a package the lock upgraded",
    )


class _ReachSelection(FrozenModel):
    """What a reach's paths select of the creations' own suites."""

    pytest_requests: tuple[_PytestRequest, ...] = Field(description="The pytest runs")
    frontend_requests: tuple[_FrontendRequest, ...] = Field(description="The npm checks")
    full_root_reasons: tuple[SelectionReason, ...] = Field(
        description="Why the full root suite runs, for a creation whose own suite it is"
    )
    notes: tuple[str, ...] = Field(description="Anything the reach could not settle")


class _SelectionContext(FrozenModel):
    """What every per-path selection reads, computed once per selection."""

    layout: RepoLayout = Field(description="The tree")
    python_consumers: Mapping[str, tuple[str, ...]] = Field(description="Each package's consumers")
    npm_consumers: Mapping[str, tuple[str, ...]] = Field(description="Each npm package's consumers")
    lockfile: LockfileChange | None = Field(description="The lockfile change, when it could be read")


@pure
def is_test_file_name(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.endswith("_test.py") or (name.startswith("test_") and name.endswith(".py"))


@pure
def _is_guarded_prose(path: str) -> bool:
    pure_path = PurePosixPath(path)
    if pure_path.suffix != _MARKDOWN_SUFFIX or _UNGUARDED_PROSE_PARTS.intersection(pure_path.parts):
        return False
    return path in _GUARDED_PROSE_ROOT_FILES or path.startswith(_GUARDED_PROSE_DIRECTORIES)


@pure
def is_docs_path(path: str) -> bool:
    """Whether a path is documentation, which selects no tests: a README or a changelog entry
    anywhere, and any other markdown outside the directories where markdown is agent-run prose,
    unless the always-run prose checks read it."""
    pure_path = PurePosixPath(path)
    if _is_guarded_prose(path):
        return False
    if pure_path.name == "README.md" or (
        pure_path.parent.name == "changelog" and pure_path.suffix == _MARKDOWN_SUFFIX
    ):
        return True
    if path.startswith(_RUNTIME_PREFIXES):
        return False
    return pure_path.suffix == _MARKDOWN_SUFFIX


@pure
def find_owning_unit(path: str) -> str | None:
    """The package or skill directory a path belongs to, or None when it has neither."""
    parts = PurePosixPath(path).parts
    if len(parts) >= 4 and "/".join(parts[:2]) in (*_PACKAGE_PARENT_DIRECTORIES, _SKILLS_DIRECTORY):
        return "/".join(parts[:3])
    return None


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise SuiteSelectionError(f"cannot read {path}: {e}") from e


def _wiring_owners(repo_root: Path, manifests: Sequence[LoadedManifest]) -> dict[str, tuple[str, ...]]:
    owners: dict[str, set[str]] = defaultdict(set)
    for loaded in manifests:
        package_directory = app_package_directory(repo_root, loaded.manifest_path)
        if package_directory is None:
            continue
        try:
            sections = find_wiring_sections(repo_root, loaded.manifest, is_user_app=loaded.record is not None)
        except ScopeComputationError as e:
            logger.warning("Skipping the wiring of {}: {}", loaded.manifest_path, e)
            continue
        for section in sections:
            owners[section.path].add(package_directory.rstrip("/"))
    return {path: tuple(sorted(directories)) for path, directories in owners.items()}


def _user_app_files(repo_root: Path, manifests: Sequence[LoadedManifest]) -> dict[str, str]:
    owners: dict[str, str] = {}
    for loaded in manifests:
        package_directory = app_package_directory(repo_root, loaded.manifest_path)
        if package_directory is None:
            continue
        for path in list_user_app_files(repo_root, loaded):
            owners[path] = package_directory.rstrip("/")
    return owners


def _projectless_user_apps(repo_root: Path, manifests: Sequence[LoadedManifest]) -> list[str]:
    """The directories of the user apps that are no Python project (a wrapped server with no
    ``pyproject.toml``). One has no venv of its own to run a suite in, and a test file it happens
    to hold is its upstream's, written for an environment the root venv is not, so no selected
    command names it."""
    directories = (
        app_package_directory(repo_root, loaded.manifest_path) for loaded in manifests if loaded.record is not None
    )
    return [
        directory.rstrip("/")
        for directory in directories
        if directory is not None and not (repo_root / directory / _PYTHON_PROJECT_FILE).is_file()
    ]


def read_projectless_user_apps(repo_root: Path) -> tuple[str, ...]:
    """The directories of the user apps that are no Python project, off the tree at ``repo_root``.
    The root ``conftest.py`` keeps the root run from collecting them, so that the root run and
    the selection leave the same test files out."""
    repo_root = repo_root.resolve()
    return tuple(_projectless_user_apps(repo_root, load_app_manifests(repo_root)))


def load_repo_layout(repo_root: Path) -> RepoLayout:
    """Read everything the selection needs off the tree at ``repo_root``."""
    repo_root = repo_root.resolve()
    tracked_files = frozenset(str(path) for path in list_tracked_files(repo_root))
    python_members = read_python_members(repo_root)
    user_packages = read_user_packages(repo_root, python_members)
    own_root_units = tuple(sorted({*read_own_root_units(repo_root, python_members), *user_packages}))
    manifests = load_app_manifests(repo_root)
    # No suite collects the tests of a directory the root run ignores and that is not an own
    # root, and naming one to the root run would override its --ignore.
    uncollected_directories = [
        *(directory for directory in read_root_ignored_directories(repo_root) if directory not in own_root_units),
        *_projectless_user_apps(repo_root, manifests),
    ]
    test_files = tuple(
        sorted(
            path
            for path in tracked_files
            if is_test_file_name(path)
            and not any(is_path_covered_by(directory, path) for directory in uncollected_directories)
        )
    )
    root_dependencies = read_root_dependencies(repo_root)
    return RepoLayout(
        repo_root=repo_root,
        tracked_files=tracked_files,
        test_files=test_files,
        own_root_units=own_root_units,
        coverage_measured_units=read_coverage_measured_units(repo_root, own_root_units),
        python_members=python_members,
        user_package_members=read_user_package_members(repo_root, user_packages),
        root_dependent_members=frozenset(
            str(member.directory) for member in python_members if member.name in root_dependencies
        ),
        npm_packages=read_npm_packages(repo_root),
        manifests=manifests,
        wiring_owners=_wiring_owners(repo_root, manifests),
        user_app_files=_user_app_files(repo_root, manifests),
        has_shell_modules=all((repo_root / path).is_file() for path in SHELL_MODULE_PATHS),
    )


def _own_root_for(layout: RepoLayout, path: str) -> str:
    for unit in layout.own_root_units:
        if is_path_covered_by(unit, path):
            return unit
    return ROOT_DIRECTORY


def _unit_has_tests(layout: RepoLayout, directory: str) -> bool:
    return any(is_path_covered_by(directory, test_file) for test_file in layout.test_files)


def _file_request(layout: RepoLayout, test_file: str, reason: SelectionReason) -> _PytestRequest | None:
    if not (layout.repo_root / test_file).is_file():
        return None
    own_root = _own_root_for(layout, test_file)
    return _PytestRequest(
        root=own_root,
        group=own_root if own_root != ROOT_DIRECTORY else PurePosixPath(test_file).parent.as_posix(),
        test_files=(test_file,),
        marker_scope=MarkerScope.EVERYTHING,
        reason=reason,
    )


def _suite_directory(directory: str) -> str:
    """A skill runs as one suite, so a directory inside one (its ``python/`` project) selects the
    whole skill."""
    unit = find_owning_unit(directory)
    if unit is not None and unit.startswith(f"{_SKILLS_DIRECTORY}/"):
        return unit
    return directory


def _whole_request(
    layout: RepoLayout,
    directory: str,
    marker_scope: MarkerScope,
    reason: SelectionReason,
) -> _PytestRequest | None:
    directory = _suite_directory(directory)
    if not (layout.repo_root / directory).is_dir() or not _unit_has_tests(layout, directory):
        return None
    own_root = _own_root_for(layout, directory)
    return _PytestRequest(
        root=own_root,
        group=own_root if own_root != ROOT_DIRECTORY else directory,
        test_files=None,
        # A root-collected unit always runs whole: the root suite deselects nothing by default,
        # and a marker run over an app none of whose tests carry the marker collects nothing,
        # which pytest fails.
        marker_scope=marker_scope if own_root != ROOT_DIRECTORY else MarkerScope.DEFAULT,
        reason=reason,
    )


def _present(requests: Iterable[_PytestRequest | None]) -> tuple[_PytestRequest, ...]:
    return tuple(request for request in requests if request is not None)


def _reason(path: str, path_class: ChangedPathClass, detail: str) -> SelectionReason:
    return SelectionReason(path=RepoRelativePath(path), path_class=path_class, detail=NonEmptyStr(detail))


def _owning_npm_package(layout: RepoLayout, path: str) -> NpmPackage | None:
    covering = [package for package in layout.npm_packages if is_path_covered_by(package.directory, path)]
    return max(covering, key=lambda package: len(package.directory)) if covering else None


def _referenced_directory_requests(layout: RepoLayout, path: str, app_directory: str) -> list[_PytestRequest]:
    """The tests beneath each directory the app references."""
    requests: list[_PytestRequest] = []
    for loaded in layout.manifests:
        owner = app_package_directory(layout.repo_root, loaded.manifest_path)
        if owner is None or owner.rstrip("/") != app_directory:
            continue
        for reference in loaded.references:
            directory = reference.path.rstrip("/")
            reason = _reason(path, ChangedPathClass.PACKAGE, f"{app_directory} references {directory}")
            requests.extend(
                _present([_whole_request(layout, directory, marker_scope=MarkerScope.DEFAULT, reason=reason)])
            )
    return requests


def _select_for_unit(context: _SelectionContext, path: str, unit: str) -> _PathOutcome:
    """A package's or skill's own suite, or only the changed test file in an app with its own
    pytest root; for a package's non-test file, also the suites of the packages that depend on it
    and of the directories an app references, and whether the root project depends on
    the package or on one of those members. A non-test file in an app's frontend selects nothing
    here."""
    layout = context.layout
    # An app's frontend is built into the app's own bundle, which no Python code of the app or
    # of a package that depends on it loads; its tests marked browser or frontend, and its npm
    # consumers, are the frontend selection's.
    if _owning_npm_package(layout, path) is not None and not is_test_file_name(path):
        return _PathOutcome()
    # Nothing else in an own-root suite imports one of its test files, so a changed one runs alone,
    # every marker included; the whole suite runs when the app's own code changes.
    if is_test_file_name(path) and unit in layout.own_root_units:
        reason = _reason(path, ChangedPathClass.PACKAGE, f"changed in {unit}")
        return _PathOutcome(pytest_requests=_present([_file_request(layout, path, reason)]))
    requests = list(
        _present(
            [
                _whole_request(
                    layout,
                    unit,
                    marker_scope=(MarkerScope.EVERYTHING if unit in layout.own_root_units else MarkerScope.DEFAULT),
                    reason=_reason(path, ChangedPathClass.PACKAGE, f"changed in {unit}"),
                )
            ]
        )
    )
    if is_test_file_name(path) or unit.startswith(f"{_SKILLS_DIRECTORY}/"):
        return _PathOutcome(pytest_requests=tuple(requests))
    import_request = _import_request(layout, path, unit)
    import_requests = () if import_request is None else (import_request,)
    requests.extend(_referenced_directory_requests(layout, path, unit))
    consumers = context.python_consumers.get(unit, ())
    for consumer in consumers:
        reason = _reason(path, ChangedPathClass.PACKAGE, f"{consumer} depends on {unit}")
        requests.extend(_present([_whole_request(layout, consumer, marker_scope=MarkerScope.DEFAULT, reason=reason)]))
    # The root project's own tests (flat scripts, shared agent scripts, skills) are the full
    # root suite.
    return _PathOutcome(
        pytest_requests=tuple(requests),
        import_requests=import_requests,
        is_root_dependency=any(member in layout.root_dependent_members for member in (unit, *consumers)),
    )


def _import_request(layout: RepoLayout, path: str, unit: str) -> _ImportRequest | None:
    """An import check for a changed Python package whose own suite has no tests: without one
    nothing would even load the changed code (an undeclared import, say) before it runs."""
    pyproject_path = layout.repo_root / unit / "pyproject.toml"
    if _unit_has_tests(layout, unit) or not pyproject_path.is_file():
        return None
    try:
        pyproject = tomllib.loads(_read_text(pyproject_path))
    except tomllib.TOMLDecodeError:
        return None
    modules = package_import_names(pyproject, layout.repo_root / unit)
    if not modules:
        return None
    return _ImportRequest(
        unit=unit,
        root=_own_root_for(layout, unit),
        modules=modules,
        reason=_reason(path, ChangedPathClass.PACKAGE, f"changed in {unit}, which has no tests"),
    )


def _import_commands(requests: Sequence[_ImportRequest]) -> list[SuiteCommand]:
    by_unit: dict[str, list[_ImportRequest]] = defaultdict(list)
    for request in requests:
        by_unit[request.unit].append(request)
    commands: list[SuiteCommand] = []
    for unit in sorted(by_unit):
        first = by_unit[unit][0]
        statement = "; ".join(f"import {module}" for module in first.modules)
        commands.append(
            _command(
                SuiteKind.IMPORT_CHECK,
                first.root,
                (*_UV_RUN, "python", "-c", statement),
                _unique_reasons(by_unit[unit]),
            )
        )
    return commands


def _frontend_requests(
    layout: RepoLayout,
    consumers: Mapping[str, tuple[str, ...]],
    package_directories: Sequence[str],
    reason: SelectionReason,
) -> tuple[list[_FrontendRequest], list[_PytestRequest]]:
    """The npm checks for some packages and their consumers, and the tests marked browser or
    frontend of every app whose frontend is among them (all of its tests, for an app the root
    suite runs)."""
    selected = sorted(
        {
            *package_directories,
            *(c for d in package_directories for c in consumers.get(d, ())),
        }
    )
    frontend = [_FrontendRequest(package_directory=directory, reason=reason) for directory in selected]
    units = sorted(
        {unit for directory in selected if (unit := find_owning_unit(f"{directory}/package.json")) is not None}
    )
    marked = list(
        _present(_whole_request(layout, unit, marker_scope=MarkerScope.FRONTEND, reason=reason) for unit in units)
    )
    return frontend, marked


def _select_for_path(context: _SelectionContext, path: str) -> _PathOutcome:
    """Everything one changed (non-documentation) path calls for."""
    layout = context.layout
    if path in _ROOT_CONFIG_FILES:
        return _PathOutcome(classes=(ChangedPathClass.ROOT_CONFIG,), is_full_root=True, is_root_dependency=True)
    if path == LOCKFILE:
        return _select_for_lockfile(context, path)
    if (
        path in ALWAYS_RUN_GUARDS
        or (PurePosixPath(path).parent.as_posix() == _GUARD_DIRECTORY and is_test_file_name(path))
        or (
            path.endswith(_MARKDOWN_SUFFIX)
            and (path.startswith(f"{_AGENT_PROSE_DIRECTORY}/") or _is_guarded_prose(path))
            and find_owning_unit(path) is None
        )
    ):
        references = _select_for_manifest_references(layout, path)
        return _PathOutcome(
            classes=(ChangedPathClass.GUARD, *references.classes),
            pytest_requests=references.pytest_requests,
        )

    classes: list[ChangedPathClass] = []
    pytest_requests: list[_PytestRequest] = []
    frontend_requests: list[_FrontendRequest] = []
    is_owned = False
    is_root_dependency = False

    if path == _SUPERVISORD_CONF or PurePosixPath(path).parent.as_posix() == _SUPERVISORD_DROPIN_DIRECTORY:
        # The always-run set checks the layout, and the wiring guards every block's OOM band;
        # the apps whose blocks the file holds run too.
        classes.append(ChangedPathClass.WIRING)
        for guard in _WIRING_GUARDS:
            if guard not in layout.tracked_files:
                raise SuiteSelectionError(f"the wiring guard {guard!r} is not tracked by git")
        pytest_requests.extend(
            _present(
                _file_request(layout, guard, _reason(path, ChangedPathClass.WIRING, "checks every program block"))
                for guard in _WIRING_GUARDS
            )
        )
        pytest_requests.extend(
            _present(
                _whole_request(
                    layout,
                    owner,
                    marker_scope=MarkerScope.DEFAULT,
                    reason=_reason(path, ChangedPathClass.WIRING, f"runs {owner}"),
                )
                for owner in layout.wiring_owners.get(path, ())
            )
        )
        is_owned = True

    user_app = layout.user_app_files.get(path)
    if user_app is not None:
        classes.append(ChangedPathClass.USER_APP_FILE)
        reason = _reason(path, ChangedPathClass.USER_APP_FILE, f"kept for {user_app}")
        pytest_requests.extend(
            _present([_whole_request(layout, user_app, marker_scope=MarkerScope.DEFAULT, reason=reason)])
        )
        is_owned = True

    npm_package = _owning_npm_package(layout, path)
    if path in _NPM_ROOT_CONFIG_FILES or npm_package is not None:
        directories = (
            [package.directory for package in layout.npm_packages] if npm_package is None else [npm_package.directory]
        )
        frontend, marked = _frontend_requests(
            layout,
            context.npm_consumers,
            directories,
            _reason(path, ChangedPathClass.FRONTEND_PACKAGE, "frontend changed"),
        )
        classes.append(ChangedPathClass.FRONTEND_PACKAGE)
        frontend_requests.extend(frontend)
        pytest_requests.extend(marked)
        is_owned = True

    import_requests: tuple[_ImportRequest, ...] = ()
    unit = find_owning_unit(path)
    if unit is not None:
        classes.append(
            ChangedPathClass.SKILL if unit.startswith(f"{_SKILLS_DIRECTORY}/") else ChangedPathClass.PACKAGE
        )
        unit_outcome = _select_for_unit(context, path, unit)
        pytest_requests.extend(unit_outcome.pytest_requests)
        import_requests = unit_outcome.import_requests
        is_root_dependency = unit_outcome.is_root_dependency
        is_owned = True
    elif path in layout.test_files:
        classes.append(ChangedPathClass.TEST_FILE)
        pytest_requests.extend(
            _present([_file_request(layout, path, _reason(path, ChangedPathClass.TEST_FILE, "changed"))])
        )
        is_owned = True

    references = _select_for_manifest_references(layout, path)
    classes.extend(references.classes)
    pytest_requests.extend(references.pytest_requests)

    if not is_owned:
        classes.append(ChangedPathClass.UNOWNED)
    return _PathOutcome(
        classes=tuple(dict.fromkeys(classes)),
        pytest_requests=tuple(pytest_requests),
        frontend_requests=tuple(frontend_requests),
        import_requests=import_requests,
        is_full_root=not is_owned or is_root_dependency,
        is_root_dependency=is_root_dependency,
    )


def _select_for_manifest_references(layout: RepoLayout, path: str) -> _PathOutcome:
    """The apps that reference the path."""
    classes: list[ChangedPathClass] = []
    requests: list[_PytestRequest] = []
    for match in match_referencing_manifests(layout.manifests, RepoRelativePath(path)):
        owner = app_package_directory(layout.repo_root, match.manifest_path)
        if owner is None:
            continue
        classes = [ChangedPathClass.MANIFEST_REFERENCE]
        reason = _reason(path, ChangedPathClass.MANIFEST_REFERENCE, f"referenced by {match.manifest.name}")
        requests.extend(
            _present([_whole_request(layout, owner.rstrip("/"), marker_scope=MarkerScope.DEFAULT, reason=reason)])
        )
    return _PathOutcome(classes=tuple(classes), pytest_requests=tuple(requests))


def _select_for_lockfile(context: _SelectionContext, path: str) -> _PathOutcome:
    """The members that depend on what the lock upgraded; the full root suite when the change
    could not be read, or when the root project depends on an upgrade directly or through one
    of those members."""
    lockfile = context.lockfile
    if lockfile is None:
        return _PathOutcome(classes=(ChangedPathClass.LOCKFILE,), is_full_root=True)
    layout = context.layout
    upgraded = ", ".join(change.name for change in lockfile.upgraded)
    requests = _present(
        _whole_request(
            layout,
            member,
            marker_scope=MarkerScope.DEFAULT,
            reason=_reason(path, ChangedPathClass.LOCKFILE, f"{member} depends on upgraded {upgraded}"),
        )
        for member in lockfile.dependent_members
    )
    is_root_dependency = lockfile.is_root_dependent or any(
        member in layout.root_dependent_members for member in lockfile.dependent_members
    )
    return _PathOutcome(
        classes=(ChangedPathClass.LOCKFILE,),
        pytest_requests=requests,
        is_full_root=is_root_dependency,
        is_root_dependency=is_root_dependency,
    )


def _read_lockfile_change(
    paths: Sequence[str], lockfile_texts: tuple[str, str] | None
) -> tuple[LockfileChange | None, str | None]:
    """What a changed ``uv.lock`` upgraded, or why that could not be read; neither when it did
    not change."""
    if LOCKFILE not in paths:
        return None, None
    if lockfile_texts is None:
        return None, "uv.lock changed, but there is no base to compare it against"
    try:
        return classify_lockfile_change(*lockfile_texts), None
    except SuiteSelectionError as e:
        return None, str(e)


def _select_for_reach(context: _SelectionContext, reach: CreationReach) -> _ReachSelection:
    """The creations' own pytest runs and npm checks that the reach's paths call for. The root
    project's own configuration runs the suite of every creation the root project collects. A
    collected creation that is no workspace member (a skill) also depends on what the root project
    depends on, so any other path the root project depends on runs its suite. When the reach's
    ``uv.lock`` change cannot be read, every creation's suite runs, with a note saying why.

    A creation that is a single file (a shared script) belongs to no package or skill, so the
    suite a change to it runs is the full root suite, where the scripts that import it are
    collected; any of those paths runs that suite for it too."""
    layout = context.layout
    lockfile, lockfile_failure = _read_lockfile_change(reach.paths, reach.lockfile_texts)
    reach_context = _SelectionContext(
        layout=layout,
        python_consumers=context.python_consumers,
        npm_consumers=context.npm_consumers,
        lockfile=lockfile,
    )

    def is_under_a_creation(directory: str) -> bool:
        return any(is_path_covered_by(creation, directory) for creation in reach.creation_directories)

    def runs_full_root(creation: str) -> bool:
        return (
            not is_docs_path(creation)
            and (layout.repo_root / creation).is_file()
            and _select_for_path(reach_context, creation).is_full_root
        )

    def suite_requests(directories: Sequence[str], reason: SelectionReason) -> list[_PytestRequest]:
        return list(
            _present(
                _whole_request(layout, directory, marker_scope=MarkerScope.DEFAULT, reason=reason)
                for directory in directories
            )
        )

    creations = [creation.rstrip("/") for creation in reach.creation_directories]
    full_root_creations = [creation for creation in creations if runs_full_root(creation)]
    root_collected = [directory for directory in creations if _own_root_for(layout, directory) == ROOT_DIRECTORY]
    on_root_project = [
        directory
        for directory in root_collected
        if not any(is_path_covered_by(member.directory, directory) for member in layout.python_members)
    ]
    pytest_requests: list[_PytestRequest] = []
    frontend_requests: list[_FrontendRequest] = []
    full_root_reasons: list[SelectionReason] = []
    for path in reach.paths:
        if is_docs_path(path):
            continue
        outcome = _select_for_path(reach_context, path)
        pytest_requests.extend(request for request in outcome.pytest_requests if is_under_a_creation(request.group))
        frontend_requests.extend(
            request for request in outcome.frontend_requests if is_under_a_creation(request.package_directory)
        )
        if not outcome.is_root_dependency:
            continue
        is_root_config = ChangedPathClass.ROOT_CONFIG in outcome.classes
        for directory in root_collected if is_root_config else on_root_project:
            reason = _reason(
                path,
                outcome.classes[-1],
                f"the root project collects {directory}"
                if is_root_config
                else f"{directory} runs on the root project, which depends on it",
            )
            if directory in full_root_creations:
                full_root_reasons.append(reason)
            else:
                pytest_requests.extend(suite_requests([directory], reason))
    notes: list[str] = []
    if lockfile_failure is not None:
        reason = _reason(LOCKFILE, ChangedPathClass.LOCKFILE, "came in, and could not be compared")
        pytest_requests.extend(
            suite_requests([creation for creation in creations if creation not in full_root_creations], reason)
        )
        if full_root_creations:
            full_root_reasons.append(reason)
        notes.append(f"{lockfile_failure}; every creation's own suite runs")
    return _ReachSelection(
        pytest_requests=tuple(pytest_requests),
        frontend_requests=tuple(frontend_requests),
        full_root_reasons=tuple(full_root_reasons),
        notes=tuple(notes),
    )


def _is_studio_command_contract_path(path: str) -> bool:
    return any(is_path_covered_by(entry, path) for entry in STUDIO_COMMAND_CONTRACT_PATHS)


def _reaches_studio_command_contract(path: str, consumers: Mapping[str, tuple[str, ...]]) -> bool:
    """Whether ``path`` is one the contract's commands run, or sits in a package one of them depends on."""
    if _is_studio_command_contract_path(path):
        return True
    unit = find_owning_unit(path)
    return unit is not None and any(_is_studio_command_contract_path(consumer) for consumer in consumers.get(unit, ()))


def _always_run_files(
    layout: RepoLayout, changed_paths: Sequence[str], consumers: Mapping[str, tuple[str, ...]]
) -> tuple[str, ...]:
    is_contract_reached = any(_reaches_studio_command_contract(path, consumers) for path in changed_paths)
    guards = [
        path
        for path in layout.test_files
        if PurePosixPath(path).parent.as_posix() == _GUARD_DIRECTORY
        and (path != STUDIO_COMMAND_CONTRACT_GUARD or is_contract_reached)
    ]
    for guard in ALWAYS_RUN_GUARDS:
        if guard not in layout.tracked_files:
            raise SuiteSelectionError(f"the always-run guard {guard!r} is not tracked by git")
    return tuple(sorted({*guards, *ALWAYS_RUN_GUARDS}))


@pure
def _relative_to_root(root: str, path: str) -> str:
    return path if root == ROOT_DIRECTORY else PurePosixPath(path).relative_to(root).as_posix()


@pure
def _unique_reasons(
    requests: Iterable[_PytestRequest | _FrontendRequest | _ImportRequest],
) -> tuple[SelectionReason, ...]:
    return tuple(dict.fromkeys(request.reason for request in requests))


def _command(
    kind: SuiteKind,
    working_directory: str,
    argv: Sequence[str],
    reasons: tuple[SelectionReason, ...],
) -> SuiteCommand:
    return SuiteCommand(
        kind=kind,
        working_directory=NonEmptyStr(working_directory),
        argv=tuple(argv),
        reasons=reasons,
    )


def _pytest_commands(
    layout: RepoLayout,
    requests: Sequence[_PytestRequest],
    always_run: Set[str],
    is_full_root: bool,
) -> list[SuiteCommand]:
    """One command per group of requests, root groups first, each own-root suite followed by
    the type check it runs apart from pytest."""
    by_group: dict[tuple[str, str], list[_PytestRequest]] = defaultdict(list)
    for request in requests:
        if request.root == ROOT_DIRECTORY and is_full_root:
            continue
        by_group[(request.root, request.group)].append(request)
    whole_root_directories = [
        group
        for (root, group), group_requests in by_group.items()
        if root == ROOT_DIRECTORY and any(request.test_files is None for request in group_requests)
    ]
    root_commands: list[SuiteCommand] = []
    own_root_commands: list[SuiteCommand] = []
    for (root, group), group_requests in sorted(
        by_group.items(), key=lambda item: (item[0][0] != ROOT_DIRECTORY, item[0])
    ):
        reasons = _unique_reasons(group_requests)
        whole = [request for request in group_requests if request.test_files is None]
        files = sorted({file for request in group_requests for file in (request.test_files or ())})
        if root == ROOT_DIRECTORY:
            targets = (
                [group]
                if whole
                else [
                    file
                    for file in files
                    if file not in always_run
                    and not any(is_path_covered_by(directory, file) for directory in whole_root_directories)
                ]
            )
            if targets:
                root_commands.append(_command(SuiteKind.PYTEST, root, (*_UV_RUN, "pytest", *targets), reasons))
            continue
        own_root_commands.extend(
            _own_root_commands(
                root,
                whole,
                files,
                root in layout.coverage_measured_units,
                reasons,
            )
        )
    return root_commands + own_root_commands


def _own_root_commands(
    root: str,
    whole: Sequence[_PytestRequest],
    files: Sequence[str],
    is_coverage_measured: bool,
    reasons: tuple[SelectionReason, ...],
) -> list[SuiteCommand]:
    """The runs of an own-root suite: every test when a file of the app outside its frontend
    changed, its default run when something it depends on did, only its browser and frontend
    tests when just a frontend it builds changed, and any files named on their own, all markers
    included; then its split-out type check when a run includes the test it replaces."""
    commands: list[SuiteCommand] = []
    partial_run = (*_UV_RUN, "pytest", *((_NO_COVERAGE_FLAG,) if is_coverage_measured else ()))
    scopes = {request.marker_scope for request in whole}
    split_type_check = _SPLIT_TYPE_CHECKS.get(root)
    relative_files = [_relative_to_root(root, file) for file in files]
    # A marker run leaves out the files that run on their own below, so no test runs twice; a
    # whole default run keeps them, since leaving tests out of it could drop it under its
    # coverage floor.
    ignored_files = tuple(f"--ignore={file}" for file in relative_files)
    is_whole_run = bool(scopes - {MarkerScope.FRONTEND})
    runs_type_check_test = split_type_check is not None and (
        is_whole_run or split_type_check.split("::")[0] in relative_files
    )
    deselect = ("--deselect", split_type_check) if split_type_check is not None and runs_type_check_test else ()
    if MarkerScope.EVERYTHING in scopes:
        argv = (*_UV_RUN, "pytest", "-m", _ALL_MARKERS_EXPRESSION, *deselect)
        commands.append(_command(SuiteKind.PYTEST, root, argv, reasons))
        return [*commands, *_split_type_check_commands(root, deselect, reasons)]
    if MarkerScope.DEFAULT in scopes:
        commands.append(_command(SuiteKind.PYTEST, root, (*_UV_RUN, "pytest", *deselect), reasons))
        if MarkerScope.FRONTEND in scopes:
            # The default run already holds the frontend-marked tests, not the browser ones.
            argv = (*partial_run, "-m", _BROWSER_MARKER, *ignored_files)
            commands.append(_command(SuiteKind.PYTEST, root, argv, reasons))
    elif MarkerScope.FRONTEND in scopes:
        argv = (*partial_run, "-m", _FRONTEND_MARKERS_EXPRESSION, *ignored_files)
        commands.append(_command(SuiteKind.PYTEST, root, argv, reasons))
    if relative_files:
        # A file named on its own runs in full, whatever its markers; a whole run may skip it.
        argv = (*partial_run, "-m", _ALL_MARKERS_EXPRESSION, *deselect, *relative_files)
        commands.append(_command(SuiteKind.PYTEST, root, argv, reasons))
    return [*commands, *_split_type_check_commands(root, deselect, reasons)]


def _split_type_check_commands(
    root: str, deselect: Sequence[str], reasons: tuple[SelectionReason, ...]
) -> list[SuiteCommand]:
    if not deselect:
        return []
    return [_command(SuiteKind.TYPE_CHECK, root, (*_UV_RUN, "ty", "check"), reasons)]


def _frontend_commands(
    layout: RepoLayout,
    requests: Sequence[_FrontendRequest],
    browser_reasons: tuple[SelectionReason, ...],
) -> list[SuiteCommand]:
    """The install and build every frontend check and browser test needs, then each check
    over every selected package at once. The install and build run only as far as they are out
    of date (``app-manifest ensure-frontends``), so a later selection over the same tree, a
    catch-up's say, repeats neither."""
    if not requests and not browser_reasons:
        return []
    reasons = _unique_reasons(requests) or browser_reasons
    commands = [
        _command(SuiteKind.FRONTEND_BUILD, ROOT_DIRECTORY, (*_UV_RUN, "app-manifest", "ensure-frontends"), reasons),
    ]
    package_by_directory = {str(package.directory): package for package in layout.npm_packages}
    directories = sorted({request.package_directory for request in requests})
    for script in _NPM_CHECK_SCRIPTS:
        workspaces = [
            f"--workspace={_relative_to_root(NPM_ROOT, directory)}"
            for directory in directories
            if script in package_by_directory[directory].scripts
        ]
        if workspaces:
            argv = ("npm", "test", *workspaces) if script == "test" else ("npm", "run", script, *workspaces)
            commands.append(_command(SuiteKind.FRONTEND_CHECK, NPM_ROOT, argv, reasons))
    # A package with no build is not type-checked by the build, so its own typecheck runs.
    unbuilt = [
        f"--workspace={_relative_to_root(NPM_ROOT, directory)}"
        for directory in directories
        if _NPM_TYPECHECK_SCRIPT in package_by_directory[directory].scripts
        and _NPM_BUILD_SCRIPT not in package_by_directory[directory].scripts
    ]
    if unbuilt:
        commands.append(
            _command(SuiteKind.FRONTEND_CHECK, NPM_ROOT, ("npm", "run", _NPM_TYPECHECK_SCRIPT, *unbuilt), reasons)
        )
    return commands


def _browser_run_reasons(
    layout: RepoLayout,
    requests: Sequence[_PytestRequest],
    full_root_reasons: Sequence[SelectionReason],
) -> tuple[SelectionReason, ...]:
    """The reasons of every run that may drive a browser, which needs the bundles built first:
    a run of an own-root suite with an npm package beneath it that includes its browser-marked
    tests, or one of its files named on their own (those tests skip, rather than fail, when the
    bundles are missing). A user package is no npm workspace package, so the shared build makes
    nothing its run uses, and its tests run from its own directory, where nothing reads this
    tree's built modules. When the tree lacks the shell's built modules, as a fresh worktree
    does, also every root-collected run of an app and the full root suite: an app's pages
    import those modules, so its browser tests fail or hang without them."""
    runs_browser = [
        request
        for request in requests
        if request.root != ROOT_DIRECTORY
        and any(is_path_covered_by(request.root, package.directory) for package in layout.npm_packages)
        and (request.test_files is not None or request.marker_scope != MarkerScope.DEFAULT)
    ]
    if layout.has_shell_modules:
        return _unique_reasons(runs_browser)
    root_app_runs = [
        request
        for request in requests
        if request.root == ROOT_DIRECTORY and is_path_covered_by(_APPS_DIRECTORY, request.group)
    ]
    return tuple(dict.fromkeys((*_unique_reasons([*runs_browser, *root_app_runs]), *full_root_reasons)))


def select_tests(
    layout: RepoLayout,
    changed_paths: Sequence[str],
    lockfile_texts: tuple[str, str] | None,
    reach: CreationReach | None,
) -> SuiteSelection:
    """The commands a set of changed paths calls for, plus the creations' own suites that
    ``reach``'s paths call for.

    ``lockfile_texts`` is the ``uv.lock`` before and after the change, when the caller could
    read both; a changed lockfile without them brings in the full root suite. A set made
    entirely of documentation selects nothing but what ``reach`` calls for.
    """
    paths = sorted(dict.fromkeys(changed_paths))
    lockfile, lockfile_failure = _read_lockfile_change(paths, lockfile_texts)
    context = _SelectionContext(
        layout=layout,
        python_consumers=python_consumers((*layout.python_members, *layout.user_package_members)),
        npm_consumers=npm_consumers(layout.npm_packages),
        lockfile=lockfile,
    )
    reached = (
        _ReachSelection(pytest_requests=(), frontend_requests=(), full_root_reasons=(), notes=())
        if reach is None
        else _select_for_reach(context, reach)
    )
    notes = list(reached.notes)
    if (
        all(is_docs_path(path) for path in paths)
        and not reached.pytest_requests
        and not reached.frontend_requests
        and not reached.full_root_reasons
    ):
        return SuiteSelection(
            commands=(),
            paths=tuple(
                ClassifiedPath(path=RepoRelativePath(path), classes=(ChangedPathClass.DOCS,)) for path in paths
            ),
            is_full_root=False,
            notes=tuple(notes),
        )

    if lockfile_failure is not None:
        notes.append(f"{lockfile_failure}; the full root suite runs")

    classified: list[ClassifiedPath] = []
    pytest_requests: list[_PytestRequest] = list(reached.pytest_requests)
    frontend_requests: list[_FrontendRequest] = list(reached.frontend_requests)
    import_requests: list[_ImportRequest] = []
    full_root_reasons: list[SelectionReason] = list(reached.full_root_reasons)
    for path in paths:
        if is_docs_path(path):
            classified.append(ClassifiedPath(path=RepoRelativePath(path), classes=(ChangedPathClass.DOCS,)))
            continue
        outcome = _select_for_path(context, path)
        classified.append(ClassifiedPath(path=RepoRelativePath(path), classes=outcome.classes))
        pytest_requests.extend(outcome.pytest_requests)
        frontend_requests.extend(outcome.frontend_requests)
        import_requests.extend(outcome.import_requests)
        if outcome.is_full_root:
            full_root_reasons.append(_reason(path, outcome.classes[-1], "full root suite"))
    is_full_root = bool(full_root_reasons)

    # Frontends first (the browser tests need their bundles), then the root-collected tests,
    # then the own-root suites
    always_run = _always_run_files(layout, changed_paths, context.python_consumers)
    commands = _frontend_commands(
        layout, frontend_requests, _browser_run_reasons(layout, pytest_requests, full_root_reasons)
    )
    if is_full_root:
        commands.append(_command(SuiteKind.FULL_ROOT, ROOT_DIRECTORY, (*_UV_RUN, "pytest"), tuple(full_root_reasons)))
    else:
        root_reasons = tuple(
            SelectionReason(path=entry.path, path_class=entry.classes[0], detail=NonEmptyStr("every change"))
            for entry in classified
            if ChangedPathClass.DOCS not in entry.classes
        )
        # Only what the reach called for runs when every changed path is documentation.
        if root_reasons:
            commands.append(
                _command(SuiteKind.ALWAYS_RUN, ROOT_DIRECTORY, (*_UV_RUN, "pytest", *always_run), root_reasons)
            )
    commands.extend(
        _with_package_syncs(
            layout,
            [
                *_pytest_commands(layout, pytest_requests, set(always_run), is_full_root),
                *_import_commands(import_requests),
            ],
        )
    )
    return SuiteSelection(
        commands=tuple(commands),
        paths=tuple(classified),
        is_full_root=is_full_root,
        notes=tuple(notes),
    )


def _with_package_syncs(layout: RepoLayout, commands: Sequence[SuiteCommand]) -> list[SuiteCommand]:
    """``commands``, with the sync of each user package's own venv put before the first
    command that runs from that package."""
    user_package_directories = {str(member.directory) for member in layout.user_package_members}
    synced: set[str] = set()
    with_syncs: list[SuiteCommand] = []
    for command in commands:
        directory = str(command.working_directory)
        if directory in user_package_directories and directory not in synced:
            synced.add(directory)
            reasons = tuple(
                dict.fromkeys(
                    reason
                    for other in commands
                    if str(other.working_directory) == directory
                    for reason in other.reasons
                )
            )
            with_syncs.append(_command(SuiteKind.PACKAGE_SYNC, ROOT_DIRECTORY, (*_PACKAGE_SYNC, directory), reasons))
        with_syncs.append(command)
    return with_syncs


def read_lockfile_texts(
    repo_root: Path, base_revision: str | None, ref_revision: str | None
) -> tuple[str, str] | None:
    """``uv.lock`` before and after a change: at ``base_revision``, and at ``ref_revision`` or,
    when that is None, in the working tree. None when there is no base to read it at; a side
    with no lockfile reads as empty."""
    if base_revision is None:
        return None
    base_text = read_file_at_revision(repo_root, base_revision, LOCKFILE) or ""
    if ref_revision is not None:
        return base_text, read_file_at_revision(repo_root, ref_revision, LOCKFILE) or ""
    head_path = repo_root / LOCKFILE
    return base_text, _read_text(head_path) if head_path.is_file() else ""


def select_tests_for_diff(repo_root: Path, diff_base: str, diff_ref: str) -> SuiteSelection:
    """The selection for what ``diff_ref`` changed since it forked from ``diff_base``.

    Raises SuiteSelectionError when ``diff_ref`` is the checked-out commit and the working tree
    holds changes it does not: the tests run against the working tree, so a selection read
    from commits alone would leave those changes untested.
    """
    repo_root = repo_root.resolve()
    changed = list_changed_files(repo_root, diff_base, diff_ref)
    if changed.ref == resolve_commit(repo_root, "HEAD"):
        _refuse_uncommitted_changes(repo_root)
    return select_tests(
        load_repo_layout(repo_root),
        changed.files,
        read_lockfile_texts(repo_root, changed.merge_base, changed.ref),
        None,
    )


def _refuse_uncommitted_changes(repo_root: Path) -> None:
    uncommitted = list_uncommitted_paths(repo_root)
    if uncommitted:
        raise SuiteSelectionError(
            "the working tree has changes the diff does not include; commit them, then run "
            "select-tests again. Files the user left unsaved are committed too, unchanged and in a "
            "commit of their own; never hide a change from git to get past this: " + ", ".join(uncommitted)
        )


def select_tests_for_pass_scope(repo_root: Path, scope: PassScope) -> SuiteSelection:
    """The selection for a harden pass, read from its scope file: every file in the diff some
    footprint accounts for or that is the pass's own change, and none of the other work that
    landed in the window. A changed ``uv.lock`` is compared against the scope file's
    ``lockfile_base``, so only what the pass upgraded counts. What the branch merged in from the
    lead after it departed (the scope file's ``incoming``) also runs the suites of the pass's
    creations it reaches through a declared dependency, and nothing else.

    Raises SuiteSelectionError when the scope file cannot tell the pass's changes from other
    work (it has no diff, or no fork point), or no longer describes the tree the tests run
    against (its diff runs to a commit other than HEAD, or the working tree holds changes).
    """
    repo_root = repo_root.resolve()
    diff = scope.diff
    if diff is None or diff.fork_point is None or diff.lockfile_base is None:
        raise SuiteSelectionError(
            "the pass scope file has no diff with a fork point, so it cannot tell the pass's own "
            "changes from other work; write it with pass-scope --diff-base and --lead-ref"
        )
    head = resolve_commit(repo_root, "HEAD")
    if diff.ref != head:
        raise SuiteSelectionError(
            f"the pass scope file's diff runs to {diff.ref}, but HEAD is {head}; run pass-scope "
            "again, then select-tests"
        )
    _refuse_uncommitted_changes(repo_root)
    others = frozenset(diff.others)
    reach = (
        None
        if diff.incoming_base is None
        else CreationReach(
            paths=diff.incoming,
            lockfile_texts=read_lockfile_texts(repo_root, diff.incoming_base, diff.fork_point),
            creation_directories=tuple(path for creation in scope.creations for path in creation.primary),
        )
    )
    return select_tests(
        load_repo_layout(repo_root),
        [path for path in diff.files if path not in others],
        read_lockfile_texts(repo_root, diff.lockfile_base, diff.ref),
        reach,
    )


def select_tests_for_paths(repo_root: Path, paths: Sequence[str], lockfile_base: str | None) -> SuiteSelection:
    """The selection for an explicit set of changed paths, as the working tree holds them;
    ``lockfile_base`` is the revision a changed ``uv.lock`` is compared against."""
    repo_root = repo_root.resolve()
    return select_tests(
        load_repo_layout(repo_root),
        [RepoRelativePath(path.removeprefix("./")) for path in paths],
        read_lockfile_texts(repo_root, lockfile_base, None),
        None,
    )


@pure
def render_command_line(command: SuiteCommand) -> str:
    """The command as one shell line runnable from the repo root."""
    joined = shlex.join(command.argv)
    if command.working_directory == ROOT_DIRECTORY:
        return joined
    return f"(cd {shlex.quote(command.working_directory)} && {joined})"


@pure
def _render_reasons(reasons: Sequence[SelectionReason]) -> str:
    shown = [f"{reason.path} ({reason.detail})" for reason in reasons[:_MAX_REASONS_SHOWN]]
    remaining = len(reasons) - len(shown)
    return "; ".join(shown) + (f"; and {remaining} more" if remaining > 0 else "")


@pure
def render_selection(selection: SuiteSelection) -> str:
    """The selection as shell lines, each command under a comment saying why it runs."""
    lines: list[str] = []
    if not selection.commands:
        lines.append(
            "# nothing changed, so nothing to run"
            if not selection.paths
            else "# every changed path is documentation, so nothing to run"
        )
    for command in selection.commands:
        lines.append(f"# {command.kind}: {_render_reasons(command.reasons)}")
        lines.append(render_command_line(command))
    lines.extend(f"# note: {note}" for note in selection.notes)
    return "\n".join(lines) + "\n"


@pure
def render_selection_json(selection: SuiteSelection) -> str:
    return f"{json.dumps(selection.model_dump(mode='json'), indent=2)}\n"
