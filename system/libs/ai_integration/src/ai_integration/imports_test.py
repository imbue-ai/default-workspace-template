"""The library imports only the standard library and its declared dependencies, and importing ``ai_integration.ai`` loads neither litellm nor openai."""

import ast
import importlib.metadata
import json
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

_DISTRIBUTION: Final = "ai-integration"
_PACKAGE: Final = "ai_integration"
# Standard library modules sys.stdlib_module_names leaves out: sysconfig's build data, named for the
# platform (e.g. _sysconfigdata__darwin_darwin), and multiprocessing's alias of __main__
_UNLISTED_STANDARD_LIBRARY_PREFIXES: Final = ("_sysconfigdata_", "__mp_main__")
_PRINT_MODULES_LOADED_BY_IMPORTING_AI: Final = (
    "import json, sys; before = set(sys.modules); import ai_integration.ai; "
    "print(json.dumps(sorted(set(sys.modules) - before)))"
)


def _requirements(distribution: str, extras: frozenset[str]) -> list[Requirement]:
    """What ``distribution`` requires when it is installed with ``extras``."""
    environments = [{"extra": extra} for extra in ("", *sorted(extras))]
    requirements = [
        Requirement(text) for text in importlib.metadata.requires(distribution) or []
    ]
    return [
        requirement
        for requirement in requirements
        if requirement.marker is None
        or any(requirement.marker.evaluate(env) for env in environments)
    ]


def _direct_dependencies() -> frozenset[str]:
    return frozenset(
        canonicalize_name(requirement.name)
        for requirement in _requirements(_DISTRIBUTION, frozenset())
    )


def _dependency_closure() -> frozenset[str]:
    """Every distribution the library requires, directly or through another."""
    seen: set[tuple[str, frozenset[str]]] = set()
    pending: list[tuple[str, frozenset[str]]] = [(_DISTRIBUTION, frozenset())]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        name, extras = current
        pending.extend(
            (canonicalize_name(requirement.name), frozenset(requirement.extras))
            for requirement in _requirements(name, extras)
        )
    return frozenset(name for name, _ in seen) - {_DISTRIBUTION}


def _is_standard_library(module: str) -> bool:
    return module in sys.stdlib_module_names or module.startswith(
        _UNLISTED_STANDARD_LIBRARY_PREFIXES
    )


def _top_level(module: str) -> str:
    return module.partition(".")[0]


def _undeclared(modules: Iterable[str], distributions: frozenset[str]) -> list[str]:
    """The top-level modules of ``modules`` that neither the standard library, this library nor ``distributions`` provide."""
    provided = {
        module
        for module, owners in importlib.metadata.packages_distributions().items()
        if any(canonicalize_name(owner) in distributions for owner in owners)
    }
    return sorted(
        module
        for module in {_top_level(name) for name in modules}
        if module != _PACKAGE
        and module not in provided
        and not _is_standard_library(module)
    )


def _imported_modules(source: str) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module)
    return imported


def _library_sources() -> list[Path]:
    return [
        path
        for path in sorted(Path(__file__).parent.glob("*.py"))
        if not path.name.endswith("_test.py") and path.name != "conftest.py"
    ]


def _modules_loaded_by_importing_ai() -> list[str]:
    """The modules a fresh interpreter loads to import ``ai_integration.ai``."""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _PRINT_MODULES_LOADED_BY_IMPORTING_AI],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(completed.stdout)


def test_the_librarys_code_imports_only_its_direct_dependencies() -> None:
    sources = _library_sources()
    direct = _direct_dependencies()

    assert {
        path.name: _undeclared(
            _imported_modules(path.read_text(encoding="utf-8")), direct
        )
        for path in sources
    } == {path.name: [] for path in sources}


def test_importing_ai_loads_only_declared_dependencies() -> None:
    loaded = _modules_loaded_by_importing_ai()

    assert "ai_integration.ai" in loaded
    assert _undeclared(loaded, _dependency_closure()) == []


def test_importing_ai_loads_neither_litellm_nor_openai() -> None:
    loaded = _modules_loaded_by_importing_ai()

    assert sorted({_top_level(name) for name in loaded} & {"litellm", "openai"}) == []
