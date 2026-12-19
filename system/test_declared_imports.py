"""Every workspace member's runtime code imports only what its ``[project] dependencies`` provide.

The root venv installs every member, so an import of a package the importer never declared still
works there, and nothing else fails on it. But ``app-manifest critical-reach`` reads what a
critical app runs off those declarations: an undeclared import hides a library the app runs, and
a change to that library goes live in the served tree with no lease and no rollback point.

A member's runtime code is what it installs (the packages uv's build backend builds) and the entry
points that run it; its tests and test support are left out. An import passes when the standard
library, the member itself, or a distribution its declared dependencies reach (transitively, as
``critical-reach`` follows them) provides it. The bare tier, which the system ``python3`` runs with
no venv, is left out too: ``test_no_type_errors.py`` holds it to its own import rule. So is a
skill ``.agents/third-party-skills.toml`` lists, which is kept as it came.
"""

from __future__ import annotations

import ast
import csv
import functools
import importlib.metadata
import inspect
import sys
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from agents_shared.validate_skill import is_third_party_skill
from app_manifest.workspace_graph import (
    normalize_distribution_name,
    read_python_members,
)
from entry_points_testing import (
    BARE_PACKAGES,
    REPO_ROOT,
    all_entry_points,
    is_bare_entry,
    is_test_file,
    project_dir,
)
from packaging.requirements import Requirement

# Top-level packages several distributions install into (imbue.imbue_common, imbue.mngr, imbue.chat).
_NAMESPACE_PACKAGES: Final = frozenset({"imbue"})
_SKILLS_DIR: Final = Path(".agents") / "skills"
_HOW_TO_FIX: Final = (
    "Each of these resolves only because the root venv installs every package: the importing "
    "package does not declare what provides it. The goal is that a package's [project] "
    "dependencies say everything its runtime code imports, because app-manifest critical-reach "
    "reads what a critical app runs off them, and a package's own environment installs nothing "
    "else. Restructure the code if that is the right shape. Fixes: add the providing package to "
    "the importer's [project] dependencies (the root pyproject's [tool.uv.sources] already names "
    "every built-in package), then run `uv lock` and `uv sync --all-packages` at the repo root; "
    "or, when the importing code is test or dev support, move it into a test file; or, when it "
    "belongs to the imported package, move it there. Never put the package on sys.path or add an "
    "`# import-path:` marker to get past this."
)


def _import_root(module: str) -> str:
    """The name a distribution installs ``module`` under: its top-level package, or one level
    down in a namespace package."""
    top_level, _, rest = module.partition(".")
    if top_level in _NAMESPACE_PACKAGES and rest:
        return f"{top_level}.{rest.partition('.')[0]}"
    return top_level


def _table(value: object) -> dict[str, object]:
    return (
        {str(key): item for key, item in value.items()}
        if isinstance(value, dict)
        else {}
    )


def _build_backend(pyproject: Mapping[str, object]) -> dict[str, object]:
    return _table(_table(_table(pyproject.get("tool")).get("uv")).get("build-backend"))


def _built_module_names(pyproject: Mapping[str, object]) -> list[str]:
    """The modules uv's build backend builds for a project: ``module-name``, by default the
    project name with dashes as underscores."""
    default = str(_table(pyproject.get("project")).get("name", "")).replace("-", "_")
    names = _build_backend(pyproject).get("module-name", default)
    if isinstance(names, list):
        return [str(name) for name in names]
    return [str(names)]


def _built_package_dirs(
    member_dir: Path, pyproject: Mapping[str, object]
) -> list[Path]:
    """Where each module the project builds lives: under ``module-root``, by default ``src``."""
    module_root = str(_build_backend(pyproject).get("module-root", "src"))
    return [
        member_dir / module_root / name.replace(".", "/")
        for name in _built_module_names(pyproject)
    ]


def _runtime_requirements(pyproject: Mapping[str, object]) -> list[Requirement]:
    dependencies = _table(pyproject.get("project")).get("dependencies")
    if not isinstance(dependencies, list):
        return []
    return [Requirement(str(text)) for text in dependencies]


def _applies(requirement: Requirement, extras: frozenset[str]) -> bool:
    if requirement.marker is None:
        return True
    return any(
        requirement.marker.evaluate({"extra": extra}) for extra in ("", *sorted(extras))
    )


def _installed_requirements(
    distribution: str, extras: frozenset[str]
) -> list[Requirement]:
    requirements = [
        Requirement(text) for text in importlib.metadata.requires(distribution) or []
    ]
    return [
        requirement for requirement in requirements if _applies(requirement, extras)
    ]


@functools.cache
def _installed_import_roots(distribution: str) -> frozenset[str]:
    """The import roots an installed distribution provides, read from its RECORD's file list.

    Not ``packages_distributions()``: it stats every listed file, which takes seconds under gVisor.
    """
    record = importlib.metadata.distribution(distribution).read_text("RECORD")
    assert record is not None, f"{distribution} has no RECORD"
    roots: set[str] = set()
    for row in csv.reader(record.splitlines()):
        parts = PurePosixPath(row[0]).parts
        top_level = parts[0] if len(parts) > 1 else inspect.getmodulename(parts[0])
        # A dotted name is no package: the .dist-info directory, or a script installed under ../../bin
        if top_level is None or "." in top_level:
            continue
        roots.add(top_level)
        if top_level in _NAMESPACE_PACKAGES and len(parts) > 2:
            roots.add(f"{top_level}.{PurePosixPath(parts[1]).stem}")
    return frozenset(roots)


class _Workspace:
    """The workspace's members as their pyprojects declare them, and what each provides."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.pyproject_by_member: dict[str, dict[str, object]] = {}
        self.dir_by_member: dict[str, Path] = {}
        for member in read_python_members(repo_root):
            member_dir = repo_root / member.directory
            self.dir_by_member[member.name] = member_dir
            self.pyproject_by_member[member.name] = tomllib.loads(
                (member_dir / "pyproject.toml").read_text(encoding="utf-8")
            )

    def import_roots(self, distribution: str) -> frozenset[str]:
        pyproject = self.pyproject_by_member.get(distribution)
        if pyproject is None:
            return _installed_import_roots(distribution)
        return frozenset(_import_root(name) for name in _built_module_names(pyproject))

    def runtime_reach(self, member: str) -> frozenset[str]:
        """Every distribution the member's ``[project] dependencies`` reach, itself included."""
        seen: set[tuple[str, frozenset[str]]] = set()
        pending: list[tuple[str, frozenset[str]]] = [(member, frozenset())]
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            name, extras = current
            pyproject = self.pyproject_by_member.get(name)
            requirements = (
                [
                    r
                    for r in _runtime_requirements(pyproject)
                    if _applies(r, frozenset())
                ]
                if pyproject is not None
                else _installed_requirements(name, extras)
            )
            pending.extend(
                (normalize_distribution_name(r.name), frozenset(r.extras))
                for r in requirements
            )
        return frozenset(name for name, _ in seen)


def _imported_modules(path: Path) -> set[str]:
    """Every absolute import in ``path``, lazy ones inside functions included."""
    imported: set[str] = set()
    for node in ast.walk(
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    ):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module)
    return imported


def _is_runtime_module(path: Path) -> bool:
    return not (
        is_test_file(path) or path.name.endswith("testing.py") or is_bare_entry(path)
    )


def _runtime_files(
    member_dir: Path, pyproject: Mapping[str, object], entry_points: Iterable[Path]
) -> list[Path]:
    """The modules the member installs and its entry points, less tests, test support and the
    bare tier."""
    package_files = [
        path
        for package_dir in _built_package_dirs(member_dir, pyproject)
        if package_dir.name not in BARE_PACKAGES
        for path in sorted(package_dir.rglob("*.py"))
    ]
    entries = [entry for entry in entry_points if project_dir(entry) == member_dir]
    return sorted(
        {path for path in [*package_files, *entries] if _is_runtime_module(path)}
    )


def _is_kept_as_it_came(repo_root: Path, member_dir: Path) -> bool:
    return member_dir.parent.parent == repo_root / _SKILLS_DIR and is_third_party_skill(
        member_dir.parent
    )


def _undeclared_imports(
    repo_root: Path, entry_points: Iterable[Path] = ()
) -> dict[str, list[str]]:
    """Each runtime file (repo-relative) that imports a module nothing its member declares
    provides, with those modules' import roots."""
    workspace = _Workspace(repo_root)
    entry_points = list(entry_points)
    offenders: dict[str, list[str]] = {}
    for member, member_dir in workspace.dir_by_member.items():
        if _is_kept_as_it_came(repo_root, member_dir):
            continue
        provided = {
            root
            for distribution in workspace.runtime_reach(member)
            for root in workspace.import_roots(distribution)
        }
        for path in _runtime_files(
            member_dir, workspace.pyproject_by_member[member], entry_points
        ):
            roots = {_import_root(module) for module in _imported_modules(path)}
            undeclared = sorted(
                root
                for root in roots
                if root not in provided
                and root.partition(".")[0] not in sys.stdlib_module_names
            )
            if undeclared:
                offenders[path.relative_to(repo_root).as_posix()] = undeclared
    return offenders


# A scan of every member reads the user's own skills as well, in a workspace whose disk and CPU
# other agents share.
@pytest.mark.timeout(60)
def test_every_members_runtime_code_imports_only_what_it_declares() -> None:
    offenders = _undeclared_imports(REPO_ROOT, all_entry_points())

    assert offenders == {}, f"{_HOW_TO_FIX}\n\nUndeclared imports by file: {offenders}"


def _write_member(
    repo_root: Path, name: str, dependencies: list[str], modules: Mapping[str, str]
) -> None:
    member_dir = repo_root / "libs" / name
    package_dir = member_dir / "src" / name.replace("-", "_")
    package_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text("")
    for module_name, source in modules.items():
        (package_dir / module_name).write_text(source)
    dependency_lines = "".join(f'    "{dependency}",\n' for dependency in dependencies)
    (member_dir / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "0.1.0"\ndependencies = [\n{dependency_lines}]\n'
    )


def _write_workspace(repo_root: Path) -> None:
    (repo_root / "pyproject.toml").write_text(
        '[project]\nname = "root"\nversion = "0.1.0"\n\n'
        '[tool.uv.workspace]\nmembers = ["libs/*"]\n'
    )
    _write_member(repo_root, "base-lib", [], {"core.py": "import json\n"})
    _write_member(
        repo_root, "middle-lib", ["base-lib"], {"core.py": "import base_lib\n"}
    )


def test_an_import_of_a_workspace_package_the_importer_never_declared_is_caught(
    tmp_path: Path,
) -> None:
    _write_workspace(tmp_path)
    _write_member(
        tmp_path,
        "app-one",
        ["base-lib"],
        {
            "routes.py": "from base_lib import core\nfrom middle_lib.core import base_lib\n"
        },
    )

    assert _undeclared_imports(tmp_path) == {
        "libs/app-one/src/app_one/routes.py": ["middle_lib"]
    }


def test_a_package_reached_through_a_declared_dependency_passes(tmp_path: Path) -> None:
    _write_workspace(tmp_path)
    _write_member(
        tmp_path, "app-one", ["middle-lib"], {"routes.py": "import base_lib.core\n"}
    )

    assert _undeclared_imports(tmp_path) == {}


def test_a_lazy_import_inside_a_function_is_caught(tmp_path: Path) -> None:
    _write_workspace(tmp_path)
    _write_member(
        tmp_path,
        "app-one",
        [],
        {
            "routes.py": "def render() -> str:\n    import middle_lib\n\n    return str(middle_lib)\n"
        },
    )

    assert _undeclared_imports(tmp_path) == {
        "libs/app-one/src/app_one/routes.py": ["middle_lib"]
    }


def test_tests_and_test_support_may_import_what_only_the_dev_environment_has(
    tmp_path: Path,
) -> None:
    _write_workspace(tmp_path)
    _write_member(
        tmp_path,
        "app-one",
        [],
        {
            "routes_test.py": "import middle_lib\n",
            "test_routes.py": "import middle_lib\n",
            "conftest.py": "import middle_lib\n",
            "testing.py": "import middle_lib\n",
        },
    )

    assert _undeclared_imports(tmp_path) == {}


def test_a_third_party_package_is_provided_by_a_declared_distribution_and_what_it_requires(
    tmp_path: Path,
) -> None:
    _write_workspace(tmp_path)
    _write_member(
        tmp_path,
        "app-one",
        ["pydantic"],
        {"models.py": "import pydantic\nimport pydantic_core\n"},
    )
    _write_member(tmp_path, "app-two", [], {"models.py": "import pydantic\n"})

    assert _undeclared_imports(tmp_path) == {
        "libs/app-two/src/app_two/models.py": ["pydantic"]
    }
