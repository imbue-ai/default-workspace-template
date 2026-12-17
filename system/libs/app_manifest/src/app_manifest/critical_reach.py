"""Which critical apps a change reaches: the apps whose manifest says ``critical = true``, and
every path whose change alters what one of them runs.

An app reaches its own directory; the supervisord files its program blocks are written in; the
code those programs run from elsewhere (a console script another package declares, a file the
command names); every Python package that code depends on when it runs, transitively, through
``[project] dependencies`` alone, since a dependency group or an extra is not installed for it
to import; when that code is a member of the root uv workspace, the root's ``pyproject.toml``
and ``uv.lock``, which resolve the virtual environment it runs in; every npm package its own npm
packages depend on; and, when one of its npm packages builds a bundle, the npm root's files,
which every bundle's build reads. Nothing here names an app or a library: all of it is read off
the tree, so a critical app or a library a change adds is reached from the tree it lands in.
"""

import configparser
import errno
import posixpath
import re
import shlex
import tomllib
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from enum import auto
from pathlib import Path
from typing import Final

from pydantic import Field

from app_manifest.errors import CriticalReachError
from app_manifest.manifest import APPS_DIRECTORY_PARTS
from app_manifest.manifest import MANIFEST_FILENAME
from app_manifest.primitives import AppName
from app_manifest.primitives import RepoRelativePath
from app_manifest.primitives import is_path_covered_by
from app_manifest.scope import LOCKFILE
from app_manifest.scope import LoadedManifest
from app_manifest.scope import WiringSection
from app_manifest.scope import find_wiring_sections
from app_manifest.scope import list_changed_files
from app_manifest.scope import load_app_manifests
from app_manifest.workspace_graph import NPM_BUILD_SCRIPT
from app_manifest.workspace_graph import NPM_ROOT_CONFIG_FILES
from app_manifest.workspace_graph import NpmPackage
from app_manifest.workspace_graph import PythonMember
from app_manifest.workspace_graph import npm_consumers
from app_manifest.workspace_graph import python_runtime_consumers
from app_manifest.workspace_graph import read_npm_packages
from app_manifest.workspace_graph import read_python_members
from app_manifest.workspace_graph import read_user_package_members
from app_manifest.workspace_graph import read_user_packages
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

# The root uv workspace's files that resolve the virtual environment its members run in.
_PYTHON_ROOT_FILES: Final[tuple[RepoRelativePath, ...]] = (RepoRelativePath("pyproject.toml"), LOCKFILE)

# A program command's word that runs a console script out of a virtual environment.
_VENV_SCRIPT_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?:^|/)\.venv/bin/(?P<script>[^/]+)$")

# The shells whose ``-c`` script a program command runs, as app-install writes every user app's program.
_SHELLS: Final[frozenset[str]] = frozenset({"bash", "sh"})


class ReachReason(LowerCaseStrEnum):
    """How a changed path reaches a critical app, strongest first."""

    OWN_TREE = auto()
    WIRING = auto()
    PROGRAM = auto()
    PYTHON_DEPENDENCY = auto()
    PYTHON_ROOT = auto()
    NPM_DEPENDENCY = auto()
    NPM_ROOT = auto()


class ReachSource(FrozenModel):
    """A directory or file whose change alters what a critical app runs."""

    path: RepoRelativePath = Field(description="The directory or file")
    reason: ReachReason = Field(description="Why its change reaches the app")


class CriticalApp(FrozenModel):
    """A critical app and everything whose change reaches it."""

    name: AppName = Field(description="The app's registered name, which its editing lease is named after")
    sources: tuple[ReachSource, ...] = Field(description="What reaches it")


class CriticalReach(FrozenModel):
    """A critical app that a change reaches, and through what."""

    app: AppName = Field(description="The app's registered name")
    source: RepoRelativePath = Field(description="The app's directory or file that the change touched")
    reason: ReachReason = Field(description="How that reaches the app")


def _check_unloaded_manifests(repo_root: Path, loaded: Sequence[LoadedManifest]) -> None:
    """Raises CriticalReachError for a manifest that did not load and might be critical: one that
    is not TOML, or says ``critical = true``. A non-critical one that fails is left to its own check."""
    loaded_paths = {entry.manifest_path.resolve() for entry in loaded}
    for manifest_path in sorted(repo_root.joinpath(*APPS_DIRECTORY_PARTS).glob(f"*/{MANIFEST_FILENAME}")):
        if manifest_path.resolve() in loaded_paths:
            continue
        try:
            raw = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
            raise CriticalReachError(f"cannot tell whether {manifest_path} is critical: {e}") from e
        if raw.get("critical") is True:
            raise CriticalReachError(f"{manifest_path} says critical = true but does not load; fix it first")


def _program_commands(repo_root: Path, wiring_sections: Sequence[WiringSection]) -> list[str]:
    """The ``command`` of every supervisord block in ``wiring_sections``."""
    commands: list[str] = []
    for wiring in wiring_sections:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(repo_root / wiring.path)
        except configparser.Error as e:
            raise CriticalReachError(f"cannot parse {repo_root / wiring.path}: {e}") from e
        commands.extend(
            parser.get(section, "command") for section in wiring.sections if parser.has_option(section, "command")
        )
    return commands


@pure
def _owning_directory(directories: Iterable[str], path: str) -> str | None:
    """The innermost of ``directories`` that ``path`` sits in."""
    covering = [directory for directory in directories if is_path_covered_by(directory, path)]
    return max(covering, key=len) if covering else None


def _split_words(text: str, is_shell_script: bool) -> list[str]:
    """``text``'s words; a shell script's operators (``&&``, ``;``, redirections) are words of their own."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=is_shell_script)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError as e:
        raise CriticalReachError(f"cannot split the program command {text!r}: {e}") from e


def _command_words(command: str, is_shell_script: bool) -> list[str]:
    """The words of a program command, each script a shell runs through ``-c`` replaced by its own words."""
    words = _split_words(command, is_shell_script)
    expanded: list[str] = []
    for index, word in enumerate(words):
        if index >= 2 and words[index - 1] == "-c" and Path(words[index - 2]).name in _SHELLS:
            expanded.extend(_command_words(word, is_shell_script=True))
        else:
            expanded.append(word)
    return expanded


@pure
def _repo_path_of_word(word: str) -> str | None:
    """The repo-relative path a program command's word names (``./a/../b`` as ``b``), or None for an
    option, an absolute path, or one that leaves the repo."""
    if word.startswith(("-", "/")):
        return None
    path = posixpath.normpath(word)
    return None if path.split("/")[0] in (".", "..") else path


def _names_repo_file(repo_root: Path, path: str) -> bool:
    """Whether ``path`` is a file of the repo; a word too long to be a file name names none."""
    try:
        return (repo_root / path).is_file()
    except OSError as e:
        if e.errno == errno.ENAMETOOLONG:
            return False
        raise CriticalReachError(f"cannot tell whether the program command's {path!r} is a file: {e}") from e


def _program_code(
    repo_root: Path, commands: Sequence[str], python_packages: Sequence[PythonMember]
) -> tuple[str, ...]:
    """What the app's programs run, as package directories (a file in no package as itself): the
    package declaring each console script a command runs, and each repo file a command names,
    a ``bash -c`` script's included."""
    directory_by_script = {script: str(package.directory) for package in python_packages for script in package.scripts}
    package_directories = [str(package.directory) for package in python_packages]
    code: list[str] = []
    for command in commands:
        for word in _command_words(command, is_shell_script=False):
            script = _VENV_SCRIPT_PATTERN.search(word)
            if script is not None:
                directory = directory_by_script.get(script.group("script"))
                if directory is not None:
                    code.append(directory)
            else:
                path = _repo_path_of_word(word)
                if path is not None and _names_repo_file(repo_root, path):
                    code.append(_owning_directory(package_directories, path) or path)
    return tuple(dict.fromkeys(code))


def _sources_for(
    app_directory: str,
    wiring_files: Sequence[str],
    program_code: Sequence[str],
    python_packages: Sequence[PythonMember],
    root_member_directories: frozenset[str],
    runtime_consumers: Mapping[str, tuple[str, ...]],
    npm_packages: Sequence[NpmPackage],
    npm_package_consumers: Mapping[str, tuple[str, ...]],
) -> tuple[ReachSource, ...]:
    sources = [ReachSource(path=RepoRelativePath(app_directory), reason=ReachReason.OWN_TREE)]
    sources.extend(
        ReachSource(path=RepoRelativePath(path), reason=ReachReason.WIRING)
        for path in wiring_files
        if not is_path_covered_by(app_directory, path)
    )
    outside_code = [code for code in program_code if not is_path_covered_by(app_directory, code)]
    sources.extend(ReachSource(path=RepoRelativePath(code), reason=ReachReason.PROGRAM) for code in outside_code)

    python_code = {
        str(package.directory)
        for package in python_packages
        if is_path_covered_by(app_directory, str(package.directory)) or str(package.directory) in outside_code
    }
    sources.extend(
        ReachSource(path=package.directory, reason=ReachReason.PYTHON_DEPENDENCY)
        for package in python_packages
        if str(package.directory) not in python_code
        and python_code.intersection(runtime_consumers.get(str(package.directory), ()))
    )
    if python_code & root_member_directories:
        sources.extend(ReachSource(path=path, reason=ReachReason.PYTHON_ROOT) for path in _PYTHON_ROOT_FILES)

    own_npm = [package for package in npm_packages if is_path_covered_by(app_directory, str(package.directory))]
    own_npm_directories = {str(package.directory) for package in own_npm}
    sources.extend(
        ReachSource(path=package.directory, reason=ReachReason.NPM_DEPENDENCY)
        for package in npm_packages
        if str(package.directory) not in own_npm_directories
        and own_npm_directories.intersection(npm_package_consumers.get(str(package.directory), ()))
    )
    if any(NPM_BUILD_SCRIPT in package.scripts for package in own_npm):
        sources.extend(
            ReachSource(path=RepoRelativePath(path), reason=ReachReason.NPM_ROOT)
            for path in sorted(NPM_ROOT_CONFIG_FILES)
        )
    return tuple(sources)


def read_critical_apps(repo_root: Path) -> tuple[CriticalApp, ...]:
    """Every critical app of the tree at ``repo_root``, with everything whose change reaches it.

    Raises CriticalReachError when a manifest that might be critical does not load, or a program
    file or command that runs a critical app cannot be read.
    """
    repo_root = repo_root.resolve()
    loaded = load_app_manifests(repo_root)
    _check_unloaded_manifests(repo_root, loaded)
    members = read_python_members(repo_root)
    python_packages = (*members, *read_user_package_members(repo_root, read_user_packages(repo_root, members)))
    root_member_directories = frozenset(str(member.directory) for member in members)
    runtime_consumers = python_runtime_consumers(python_packages)
    npm_packages = read_npm_packages(repo_root)
    npm_package_consumers = npm_consumers(npm_packages)
    critical_apps: list[CriticalApp] = []
    for entry in loaded:
        if not entry.manifest.critical:
            continue
        app_directory = entry.manifest_path.resolve().parent.relative_to(repo_root).as_posix()
        wiring_sections = find_wiring_sections(repo_root, entry.manifest, is_user_app=entry.record is not None)
        program_code = _program_code(repo_root, _program_commands(repo_root, wiring_sections), python_packages)
        critical_apps.append(
            CriticalApp(
                name=AppName(entry.manifest.name),
                sources=_sources_for(
                    app_directory,
                    [str(wiring.path) for wiring in wiring_sections],
                    program_code,
                    python_packages,
                    root_member_directories,
                    runtime_consumers,
                    npm_packages,
                    npm_package_consumers,
                ),
            )
        )
    return tuple(critical_apps)


@pure
def match_critical_reach(critical_apps: Sequence[CriticalApp], paths: Iterable[str]) -> tuple[CriticalReach, ...]:
    """Each critical app the paths reach, once per source they touched, with its strongest reason. A
    path reaches a source it sits in, and a directory path also reaches every source inside it.

    Raises InvalidManifestValueError for a path that is not repo-root-relative (absolute, or with
    a ``..``, ``.`` or empty segment), since such a path would match no source."""
    normalized = [RepoRelativePath(path.removeprefix("./")).rstrip("/") for path in paths]
    strongest: dict[tuple[str, str], ReachReason] = {}
    reasons = list(ReachReason)
    for app in critical_apps:
        for source in app.sources:
            if not any(
                is_path_covered_by(source.path, path) or is_path_covered_by(path, source.path) for path in normalized
            ):
                continue
            key = (str(app.name), str(source.path))
            known = strongest.get(key)
            if known is None or reasons.index(source.reason) < reasons.index(known):
                strongest[key] = source.reason
    return tuple(
        CriticalReach(app=AppName(app), source=RepoRelativePath(source), reason=reason)
        for (app, source), reason in sorted(strongest.items())
    )


def find_critical_reach(repo_root: Path, paths: Sequence[str]) -> tuple[CriticalReach, ...]:
    """The critical apps that a change to ``paths`` reaches, judged by the tree at ``repo_root``."""
    return match_critical_reach(read_critical_apps(repo_root), paths)


def find_critical_reach_for_diff(repo_root: Path, diff_base: str, diff_ref: str) -> tuple[CriticalReach, ...]:
    """The critical apps that what ``diff_ref`` changed since it forked from ``diff_base`` reaches,
    judged by the tree at ``repo_root``."""
    changed = list_changed_files(repo_root.resolve(), diff_base, diff_ref)
    return find_critical_reach(repo_root, changed.files)


@pure
def render_critical_reach(reaches: Sequence[CriticalReach]) -> str:
    """One line per reach, ``<app> <- <source> (<reason>)``; empty when nothing is reached."""
    return "".join(f"{reach.app} <- {reach.source} ({reach.reason.value.replace('_', ' ')})\n" for reach in reaches)
