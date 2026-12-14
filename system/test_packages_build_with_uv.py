"""Every Python package of the workspace is built by uv's own backend.

uv builds a project itself, in milliseconds, only when the project's backend is
``uv_build`` and its ``uv_build`` requirement admits the uv that is running. With any
other backend, or a requirement that leaves the running uv out, uv starts a build
process for that package in every new checkout: each worker's worktree, each update's
fresh environment. Under gVisor that is about a third of a second a package, and the
root workspace alone has more than fifty.

The uv that is running is the pinned ``UV_VERSION`` in a new workspace, and anything
back to the root ``required-version`` in an older one, which keeps the uv its image was
built with. So a requirement has to admit both ends.

The user's own skills, apps, services and libs are held to this like the built-in ones.
A skill or app that came from elsewhere is left as it came.
"""

import re
import tomllib
from pathlib import Path

from agents_shared import validate_skill
from app_manifest.records import AppOrigin, app_directory_prefix, load_all_records
from workspace_bare_scripts import user_packages

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SETUP_SYSTEM_PATH = _REPO_ROOT / "system" / "scripts" / "setup_system.sh"
_SCAFFOLD_PATHS = (
    _REPO_ROOT / ".agents/shared/scripts/agents_shared/scaffold_skill.py",
    _REPO_ROOT
    / ".agents/skills/build-app/python/build_app_skill/scaffold_flask_lib.py",
)
_MIGRATION_REFERENCE = ".agents/shared/references/python-packaging-migration.md"

_PINNED_UV_PATTERN = re.compile(r'^: "\$\{UV_VERSION:=([^}]*)\}"', re.MULTILINE)
_REQUIRED_UV_PATTERN = re.compile(r">=(\d+(?:\.\d+)*)")
_UV_BUILD_BOUNDS_PATTERN = re.compile(r"uv_build>=(\d+(?:\.\d+)*),<(\d+(?:\.\d+)*)")
_SCAFFOLDED_REQUIREMENT_PATTERN = re.compile(r'requires = \["([^"]*)"\]')


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _uv_versions_a_workspace_runs() -> tuple[str, str]:
    """The oldest uv a workspace may run (the floor of the root ``required-version``) and
    the one a new workspace is built with."""
    root_uv = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())["tool"]["uv"]
    required = _REQUIRED_UV_PATTERN.fullmatch(root_uv["required-version"])
    assert required is not None, (
        "the root required-version is no longer a bare `>=<version>`"
    )
    pinned = _PINNED_UV_PATTERN.search(_SETUP_SYSTEM_PATH.read_text())
    assert pinned is not None, f"no UV_VERSION default in {_SETUP_SYSTEM_PATH}"
    return required.group(1), pinned.group(1)


def _package_directories() -> list[Path]:
    """Every package the workspace installs and keeps: the root workspace's members and the
    user packages, less the skills and apps that came from elsewhere."""
    third_party = validate_skill.third_party_skills(_REPO_ROOT / ".agents")
    installed_apps = {
        app_directory_prefix(record)
        for record in load_all_records(_REPO_ROOT)
        if record.origin is AppOrigin.INSTALLED
    }
    directories: list[Path] = []
    for member in user_packages.built_in_members(_REPO_ROOT):
        for directory in sorted(_REPO_ROOT.glob(member)):
            # A globbed member is a skill's python/ project, inside the skill's directory.
            if "*" in member and directory.parent.name in third_party:
                continue
            directories.append(directory)
    for relative in user_packages.user_packages(_REPO_ROOT):
        if relative not in installed_apps:
            directories.append(_REPO_ROOT / relative)
    return directories


def _requirement_problem(
    requirements: list[str], oldest_uv: str, pinned_uv: str
) -> str | None:
    """Why some uv a workspace may run would not take ``requirements`` as its own backend, or
    ``None`` when each would."""
    if len(requirements) != 1:
        return (
            f"requires {requirements!r} where exactly one uv_build requirement belongs"
        )
    bounds = _UV_BUILD_BOUNDS_PATTERN.fullmatch(requirements[0])
    if bounds is None:
        return (
            f"requires {requirements[0]!r}, not the `uv_build>=<oldest>,<<upper>` shape"
        )
    lowest, upper = bounds.groups()
    left_out = [
        version
        for version in (oldest_uv, pinned_uv)
        if not _version_key(lowest) <= _version_key(version) < _version_key(upper)
    ]
    if left_out:
        return f"requires {requirements[0]!r}, which leaves out uv {' and '.join(left_out)}"
    return None


def test_every_package_is_built_by_uv_itself() -> None:
    oldest_uv, pinned_uv = _uv_versions_a_workspace_runs()
    problems: list[str] = []
    for directory in _package_directories():
        pyproject = directory / "pyproject.toml"
        build_system = tomllib.loads(pyproject.read_text()).get("build-system")
        # A project with no build system is never built or installed.
        if build_system is None:
            continue
        where = pyproject.relative_to(_REPO_ROOT)
        if build_system.get("build-backend") != "uv_build":
            problems.append(
                f"{where} builds with {build_system.get('build-backend')!r}"
            )
            continue
        problem = _requirement_problem(
            build_system.get("requires", []), oldest_uv, pinned_uv
        )
        if problem is not None:
            problems.append(f"{where} {problem}")
    for scaffold in _SCAFFOLD_PATHS:
        scaffolded = _SCAFFOLDED_REQUIREMENT_PATTERN.findall(scaffold.read_text())
        problem = _requirement_problem(scaffolded, oldest_uv, pinned_uv)
        if problem is not None:
            problems.append(
                f"{scaffold.relative_to(_REPO_ROOT)}, in the pyproject.toml it writes, {problem}"
            )

    assert not problems, (
        "These packages are not built by uv itself, so every new checkout (each worker "
        "launched, each update) starts a build process for each of them:\n"
        + "\n".join(problems)
        + "\nConvert each one, the user's own included: it is an edit to its pyproject.toml alone. "
        f'Set `[build-system]` to `requires = ["uv_build>={oldest_uv},<1"]` and '
        '`build-backend = "uv_build"`, delete its `[tool.hatch...]` tables, and say where its '
        "code is when that is not `src/<project name>/` (`[tool.uv.build-backend] module-root`, "
        f'`""` for a skill). The bounds take in the root required-version ({oldest_uv}) and '
        f"UV_VERSION {pinned_uv}. {_MIGRATION_REFERENCE} ('A package another backend builds') "
        "has the steps, and what to do with a package that needs more than a pyproject.toml edit."
    )
