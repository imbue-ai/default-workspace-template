"""The library imports only the standard library and its declared dependencies; importing ``ai_integration.ai`` or ``ai_integration.account_index`` loads neither litellm nor openai, and ``account_index`` loads no mngr or chat code."""

import ast
import functools
import importlib.metadata
import json
import subprocess
import sys
from collections.abc import Iterable
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

_DISTRIBUTION: Final = "ai-integration"
_PACKAGE: Final = "ai_integration"
# Standard library modules sys.stdlib_module_names leaves out: sysconfig's build data, named for the
# platform (e.g. _sysconfigdata__darwin_darwin), and multiprocessing's alias of __main__
_UNLISTED_STANDARD_LIBRARY_PREFIXES: Final = ("_sysconfigdata_", "__mp_main__")
# Top-level packages several distributions install into, e.g. imbue.imbue_common and imbue.mngr
_NAMESPACE_PACKAGES: Final = frozenset({"imbue"})
_PRINT_MODULES_LOADED_BY_IMPORTING: Final = (
    "import importlib, json, sys; before = set(sys.modules); "
    "importlib.import_module(sys.argv[1]); "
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


def _import_root(module: str) -> str:
    """The package a distribution installs ``module`` under: its top-level one, or one level down in a namespace package."""
    top_level, _, rest = module.partition(".")
    if top_level in _NAMESPACE_PACKAGES and rest:
        return f"{top_level}.{_top_level(rest)}"
    return top_level


@functools.cache
def _owners_by_top_level() -> Mapping[str, list[str]]:
    """The distributions that install each top-level package, read once: it parses every installed distribution's metadata."""
    return importlib.metadata.packages_distributions()


def _provided_import_roots(distributions: frozenset[str]) -> set[str]:
    owners_by_top_level = _owners_by_top_level()
    provided = {
        top_level
        for top_level, owners in owners_by_top_level.items()
        if any(canonicalize_name(owner) in distributions for owner in owners)
    }
    for namespace in _NAMESPACE_PACKAGES:
        for owner in owners_by_top_level.get(namespace, []):
            if canonicalize_name(owner) in distributions:
                provided.update(
                    f"{namespace}.{Path(file.parts[1]).stem}"
                    for file in importlib.metadata.files(owner) or ()
                    if len(file.parts) > 2 and file.parts[0] == namespace
                )
    return provided


def _undeclared(modules: Iterable[str], distributions: frozenset[str]) -> list[str]:
    """The import roots of ``modules`` that neither the standard library, this library nor ``distributions`` provide."""
    provided = _provided_import_roots(distributions)
    return sorted(
        root
        for root in {_import_root(name) for name in modules}
        if root != _PACKAGE and root not in provided and not _is_standard_library(root)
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


def _modules_loaded_by_importing(module: str) -> list[str]:
    """The modules a fresh interpreter loads to import ``module``."""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _PRINT_MODULES_LOADED_BY_IMPORTING, module],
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


def test_a_module_in_a_namespace_package_is_provided_only_by_its_own_distribution() -> (
    None
):
    assert _undeclared(
        ["imbue", "imbue.imbue_common.frozen_model", "imbue.mngr.main"],
        frozenset({"imbue-common"}),
    ) == ["imbue.mngr"]


def test_importing_ai_loads_only_declared_dependencies() -> None:
    loaded = _modules_loaded_by_importing("ai_integration.ai")

    assert "ai_integration.ai" in loaded
    assert _undeclared(loaded, _dependency_closure()) == []


def test_importing_ai_loads_neither_litellm_nor_openai() -> None:
    loaded = _modules_loaded_by_importing("ai_integration.ai")

    assert sorted({_top_level(name) for name in loaded} & {"litellm", "openai"}) == []


def test_importing_the_account_index_loads_neither_litellm_openai_mngr_nor_the_chat() -> (
    None
):
    loaded = _modules_loaded_by_importing("ai_integration.account_index")

    assert {"ai_integration.account_index", "ai_integration.account_types"} <= set(
        loaded
    )
    assert (
        sorted(
            {_import_root(name) for name in loaded}
            & {
                "litellm",
                "openai",
                "imbue.mngr",
                "imbue.chat",
                "app_manifest",
                "pexpect",
                "pyte",
            }
        )
        == []
    )
