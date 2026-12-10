"""Where the workspace's Python entry points are, and which interpreter each one runs under.

An entry point is either a module of a package with a top-level ``if __name__ == "__main__":``
block, run by its own path, or a stub: a top-level ``.py`` file in a scripts directory
(``system/scripts``, ``.agents/shared/scripts``, ``.agents/skills/<name>/scripts``) that imports
its package, kept where something outside the release calls a fixed path or the script runs with
no venv and imports its own package. An entry's tier is its package's -- an entry into a bare
package runs under the system ``python3`` with no venv (stdlib only), any other runs from the
root venv (``uv run --no-sync``) -- except for the bare modules of venv packages listed below,
a bare skill's single script, a few standalone stdlib scripts, and the stubs of stdlib-only
libraries. See .agents/shared/references/running-python.md.
"""

from __future__ import annotations

import ast
from pathlib import Path

from agents_shared.validate_skill import (
    bare_skill_module,
    is_third_party_skill,
    package_entry_modules,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SYSTEM_SCRIPTS = REPO_ROOT / "system" / "scripts"
UPDATE_SELF_SCRIPTS = REPO_ROOT / ".agents" / "skills" / "update-self" / "scripts"

# The packages the system python3 runs: stdlib only, no venv.
BARE_PACKAGES = frozenset({"workspace_bare_scripts", "update_self_skill"})

# Modules of venv packages that import only the standard library and the bare packages, so
# they run under the system python3 too. One that needs a bare package puts its root on
# sys.path itself when it runs by its path.
BARE_MODULES = (
    REPO_ROOT
    / ".agents"
    / "skills"
    / "notify-user"
    / "python"
    / "notify_user_skill"
    / "notify_user.py",
    REPO_ROOT
    / ".agents"
    / "skills"
    / "connect-external-service"
    / "python"
    / "connect_external_service_skill"
    / "request_secret.py",
    REPO_ROOT
    / ".agents"
    / "shared"
    / "scripts"
    / "agents_shared"
    / "resolve_template_base.py",
    REPO_ROOT
    / ".agents"
    / "shared"
    / "scripts"
    / "agents_shared"
    / "preview_wrapper_server.py",
)

# The only directories bare code may put on sys.path: where the bare packages and the
# stdlib-only libraries live. The bare type check searches exactly these.
BARE_SEARCH_PATHS = (
    SYSTEM_SCRIPTS,
    UPDATE_SELF_SCRIPTS.parent / "python",
    REPO_ROOT / "system" / "libs" / "tk_command_parsing" / "src",
    REPO_ROOT / "system" / "services" / "oom_priority" / "src",
    REPO_ROOT / "system" / "libs" / "chat_background_tasks" / "src",
    REPO_ROOT / "system" / "libs" / "app_registration" / "src",
    REPO_ROOT / "system" / "libs" / "workspace_update_control" / "src",
)

# Bare scripts outside the bare packages (standalone scripts, and stubs of stdlib-only
# libraries): the system python3 runs each by its path, and it imports only the standard
# library and the stdlib-only libraries.
STANDALONE_BARE_DIRS = (REPO_ROOT / "system" / "services" / "oom_priority" / "bin",)
STANDALONE_BARE_SCRIPTS = (
    REPO_ROOT / "catalog" / "build_catalog_from_export.py",
    REPO_ROOT / "system" / "apps" / "datalib" / "launch_datalib_http.py",
    REPO_ROOT / "system" / "libs" / "routines" / "tick_gate.py",
    SYSTEM_SCRIPTS / "forward_port.py",
    SYSTEM_SCRIPTS / "update_dispatcher_tick.py",
    SYSTEM_SCRIPTS / "install_update_dispatcher_cron.py",
)

# ``python -c`` source taking an entry's path: imports the entry the way running it would (its
# directory first on sys.path) without running its __main__ block, then prints every top-level
# module left loaded, as JSON.
IMPORT_PROBE = """
import importlib.util, json, sys
path = sys.argv[1]
sys.path.insert(0, path.rsplit("/", 1)[0])
spec = importlib.util.spec_from_file_location("_entry_point_probe", path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
print(json.dumps(sorted({name.split(".")[0] for name in sys.modules})))
"""


def workspace_skill_dirs(repo_root: Path = REPO_ROOT) -> list[Path]:
    """The skills held to the workspace's checks: every one but those listed as third parties'."""
    return [
        skill_dir
        for skill_dir in sorted((repo_root / ".agents" / "skills").glob("*/"))
        if not is_third_party_skill(skill_dir)
    ]


def scripts_dirs(repo_root: Path = REPO_ROOT) -> list[Path]:
    return [
        repo_root / "system" / "scripts",
        repo_root / ".agents" / "shared" / "scripts",
        *(
            skill_dir / "scripts"
            for skill_dir in workspace_skill_dirs(repo_root)
            if (skill_dir / "scripts").is_dir()
        ),
    ]


def project_dirs(repo_root: Path = REPO_ROOT) -> list[Path]:
    """The uv projects whose packages hold the workspace's scripts."""
    return [
        repo_root / "system" / "scripts",
        repo_root / ".agents" / "shared" / "scripts",
        *(
            skill_dir / "python"
            for skill_dir in workspace_skill_dirs(repo_root)
            if (skill_dir / "python").is_dir()
        ),
    ]


def module_entry_points(repo_root: Path = REPO_ROOT) -> list[Path]:
    """The package modules run by their own path."""
    return [
        module
        for directory in project_dirs(repo_root)
        for module in package_entry_modules(directory)
    ]


def is_test_file(path: Path) -> bool:
    return (
        path.name.endswith("_test.py")
        or path.name.startswith("test_")
        or path.name == "conftest.py"
    )


def entry_files(scripts_dir: Path) -> list[Path]:
    return sorted(path for path in scripts_dir.glob("*.py") if not is_test_file(path))


def all_entry_points() -> list[Path]:
    """Every entry point, venv and bare: the scripts directories' stubs, the package modules run
    by their own path, and the standalone bare ones."""
    entries = [
        entry for directory in scripts_dirs() for entry in entry_files(directory)
    ]
    entries += [
        path for directory in STANDALONE_BARE_DIRS for path in entry_files(directory)
    ]
    entries += STANDALONE_BARE_SCRIPTS
    entries += module_entry_points()
    return entries


def project_dir(entry: Path) -> Path:
    """The uv project an entry's package lives in: the package's parent for a module, else
    the stub's own dir, or a skill's ``python/``."""
    if (entry.parent / "__init__.py").is_file():
        return entry.parent.parent
    skill_project = entry.parent.parent / "python"
    return (
        skill_project if (skill_project / "pyproject.toml").is_file() else entry.parent
    )


def entry_package(entry: Path) -> str | None:
    """The package a stub imports from, or None for a file that imports none of its own."""
    for node in ast.walk(ast.parse(entry.read_text(), filename=str(entry))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            package = node.module.split(".")[0]
            if (project_dir(entry) / package / "__init__.py").is_file():
                return package
    return None


def bare_skill_modules(repo_root: Path = REPO_ROOT) -> list[Path]:
    """Every bare skill's single script."""
    return [
        module
        for skill_dir in workspace_skill_dirs(repo_root)
        if (module := bare_skill_module(skill_dir)) is not None
    ]


def is_bare_entry(path: Path) -> bool:
    if path in STANDALONE_BARE_SCRIPTS or path.parent in STANDALONE_BARE_DIRS:
        return path.is_file()
    if path in BARE_MODULES:
        return path.is_file()
    if path.parent.name == "scripts" and bare_skill_module(path.parent.parent) == path:
        return True
    if (path.parent / "__init__.py").is_file():
        return path.is_file() and path.parent.name in BARE_PACKAGES
    return path.is_file() and entry_package(path) in BARE_PACKAGES
