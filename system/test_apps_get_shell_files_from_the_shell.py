"""Every app gets the shell's browser-side files from the running shell, never from its build.

The shell's frontend build writes ``app_contract.js``, ``context_menu.js`` and the page kit
(``workspace_theme.js``, ``workspace_theme.css``) into a gitignored directory of the shell's. Code
that reads them from there by path finds them only from the repo root of a built checkout. The
app SDK's ``register_shell_module_routes`` fetches them from the running shell instead, and a test
points it at a stand-in for the shell through ``MINDS_WORKSPACE_SERVER_URL``.

The shell, which builds and serves them, ``app_manifest``, which names where the build puts
them, and ``test_app_sdk_shell_contract.py``, which holds the SDK to that list, are exempt, as
is code kept as it came (an app installed from elsewhere or a third party's skill) and a
wrapped server: an app with no Python project has no SDK to reach for, so the build-app skill
has it serve the contract from the build.
"""

import re
import subprocess
from pathlib import Path, PurePosixPath

from agents_shared.validate_skill import third_party_skills
from app_manifest.records import AppOrigin, app_directory_prefix, load_all_records
from app_manifest.selection import load_repo_layout, read_projectless_user_apps
from app_manifest.workspace_graph import (
    APP_MANIFEST_TOOL_TABLE,
    SHELL_BUILD_DECLARATION_KEY,
)
from imbue.app_sdk.shell_modules import SHELL_STATIC_CONTENT_TYPE_BY_NAME

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXEMPT_PREFIXES = (
    "system/apps/system_interface/",
    "system/libs/app_manifest/",
    "system/test_app_sdk_shell_contract.py",
    "system/test_apps_get_shell_files_from_the_shell.py",
)
_SCANNED_SUFFIXES = frozenset({".py", ".html", ".js", ".mjs", ".ts", ".tsx"})
_TEST_HELPER_FILE_NAMES = frozenset({"conftest.py", "testing.py"})
_SHELL_FILE_NAMES = f"({'|'.join(map(re.escape, SHELL_STATIC_CONTENT_TYPE_BY_NAME))})"
# The registry's names for the built files.
_SHELL_BUILD_CONSTANT = re.compile(
    r"\bSHELL_(APP_CONTRACT_PATH|CONTEXT_MENU_PATH|MODULE_PATHS|PAGE_KIT_PATHS|STATIC_FILE_PATHS)\b"
)
_SHELL_BUILD_DIRECTORY = re.compile(r"system_interface/static")
# A file's full path in the build directory.
_SHELL_FILE_BUILD_PATH = re.compile(rf"system_interface/static\S*\b{_SHELL_FILE_NAMES}")
# A file named by its bare name, as a set of the names served from the build directory names it.
# A page's import of ``"/_static/context_menu.js"`` is no bare name.
_SHELL_FILE_NAME = re.compile(rf"""["']{_SHELL_FILE_NAMES}["']""")
# A test standing in for the shell (replacing the SDK's fetch, or pointing the SDK at a server of
# its own), which reads the build directory only to answer for a file. An app's own code names
# the shell's URL setting to reach the shell, so only test code counts as a stand-in.
_SHELL_STAND_IN = re.compile(
    r"\b(fetch_from_shell|SHELL_URL_ENVIRONMENT_VARIABLE|MINDS_WORKSPACE_SERVER_URL)\b"
)
_CODE_REFERENCE = ".agents/shared/references/apps/code.md"
# A use of the stand-in that serves this checkout's build, whose package must declare that its
# tests need that build, so the test gate builds it first in a tree that lacks it. app_manifest
# defines it; agents_shared's ``opened_frame_page`` (the UI sketch frame's page) serves through it.
_SHELL_BUILD_USE = re.compile(r"\b(serving_built_shell_modules|opened_frame_page)\b")
_SHELL_BUILD_USE_EXEMPT_PREFIXES = (
    "system/libs/app_manifest/",
    "system/test_apps_get_shell_files_from_the_shell.py",
)


def _exempt_directories() -> set[tuple[str, ...]]:
    """The path prefixes of code kept as it came (each installed app and third-party skill) and
    of each wrapped server."""
    installed_apps = {
        PurePosixPath(app_directory_prefix(record)).parts
        for record in load_all_records(_REPO_ROOT)
        if record.origin is AppOrigin.INSTALLED
    }
    skills = {
        (".agents", "skills", name)
        for name in third_party_skills(_REPO_ROOT / ".agents")
    }
    wrapped_servers = {
        PurePosixPath(directory).parts
        for directory in read_projectless_user_apps(_REPO_ROOT)
    }
    return installed_apps | skills | wrapped_servers


def _listed_files(
    suffixes: frozenset[str], exempt_prefixes: tuple[str, ...]
) -> list[str]:
    """The repo-relative files with one of ``suffixes``, tracked or new and not ignored, outside
    ``exempt_prefixes`` and the exempt directories."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    exempt = _exempt_directories()
    return sorted(
        relative
        for relative in set(listed)
        if PurePosixPath(relative).suffix in suffixes
        and not relative.startswith(exempt_prefixes)
        and PurePosixPath(relative).parts[:3] not in exempt
        and (_REPO_ROOT / relative).is_file()
    )


def _scanned_files() -> list[str]:
    """The source files to scan for reads of the shell's build."""
    return _listed_files(_SCANNED_SUFFIXES, _EXEMPT_PREFIXES)


def _is_test_code(relative: str) -> bool:
    name = PurePosixPath(relative).name
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name in _TEST_HELPER_FILE_NAMES
    )


def _shell_build_read_lines(
    source: str, is_python: bool, is_test_code: bool
) -> list[tuple[int, str]]:
    """The numbered lines of ``source`` that read a shell file from the shell's build: its full
    path anywhere, and in Python a registry constant naming one, or the build directory in a file
    that names one there or, in test code, stands in for the shell."""
    names_a_file = is_python and (
        _SHELL_FILE_NAME.search(source) is not None
        or (is_test_code and _SHELL_STAND_IN.search(source) is not None)
    )
    return [
        (number, line)
        for number, line in enumerate(source.splitlines(), start=1)
        if _SHELL_FILE_BUILD_PATH.search(line)
        or (is_python and _SHELL_BUILD_CONSTANT.search(line))
        or (names_a_file and _SHELL_BUILD_DIRECTORY.search(line))
    ]


def test_the_scan_catches_each_read_of_a_shell_file_and_leaves_its_routes_alone() -> (
    None
):
    build = '"system/apps/system_interface/imbue/system_interface/static/_static'
    reads_a_file = "\n".join(
        [
            "from app_manifest.registry import SHELL_MODULE_PATHS",
            "SHELL_MODULES = {path.name: path for path in SHELL_MODULE_PATHS}",
            f'CONTEXT_MENU = Path({build}/context_menu.js")',
            f'SHELL_STATIC = REPO_ROOT / {build}"',
            'SERVED_NAMES = {"workspace_theme.css"}',
            "BUILT = [path for path in SHELL_STATIC_FILE_PATHS if path.is_file()]",
            'PAGE = \'<script type="module" src="/_static/context_menu.js"></script>\'',
        ]
    )
    # A page that imports the files from its own origin, and an app's own code reaching the shell.
    serves_through_the_sdk = "\n".join(
        [
            'PAGE = \'<script type="module" src="/_static/context_menu.js"></script>\'',
            'SHELL_URL = os.environ.get("MINDS_WORKSPACE_SERVER_URL", "http://127.0.0.1:8000")',
            "register_shell_module_routes(app)",
        ]
    )
    # Browser tests' hand-made stand-ins for the shell, answering with the build: one replaces the
    # SDK's fetch, the other serves the build and points the SDK at itself.
    replaces_the_fetch = "\n".join(
        [
            f'SHELL_STATIC = REPO_ROOT / {build}"',
            'monkeypatch.setattr(shell_modules, "fetch_from_shell", lambda path: (SHELL_STATIC / path).read_bytes())',
        ]
    )
    serves_the_build = "\n".join(
        [
            f'SHELL_STATIC = REPO_ROOT / {build}"',
            "app.add_url_rule('/_static/<name>', view_func=lambda name: (SHELL_STATIC / name).read_bytes())",
            "monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, url)",
        ]
    )
    # A page that imports the contract through a server of the workspace's files, and one that imports it from its own
    # origin.
    page_reads_the_build = (
        '<script type="module">\n'
        'import("/home/user/workspace/system/apps/system_interface/imbue/system_interface/static/_static/app_contract.js")\n'
        "</script>"
    )
    page_imports_from_its_origin = (
        '<script type="module" src="/_static/app_contract.js"></script>'
    )

    assert [
        number for number, _ in _shell_build_read_lines(reads_a_file, True, False)
    ] == [1, 2, 3, 4, 6]
    assert _shell_build_read_lines(serves_through_the_sdk, True, False) == []
    for stand_in in (replaces_the_fetch, serves_the_build):
        assert [
            number for number, _ in _shell_build_read_lines(stand_in, True, True)
        ] == [1]
    assert [
        number
        for number, _ in _shell_build_read_lines(page_reads_the_build, False, False)
    ] == [2]
    assert _shell_build_read_lines(page_imports_from_its_origin, False, False) == []


def test_nothing_but_the_shell_reads_its_build() -> None:
    reads: list[str] = []
    for relative in _scanned_files():
        source = (_REPO_ROOT / relative).read_text(encoding="utf-8")
        is_python = relative.endswith(".py")
        for number, line in _shell_build_read_lines(
            source, is_python, is_python and _is_test_code(relative)
        ):
            reads.append(f"{relative}:{number}: {line.strip()}")

    assert not reads, (
        "These read the shell's browser-side files (app_contract.js, context_menu.js, workspace_theme.js, "
        "workspace_theme.css) from its gitignored build by path, which works only from the root of a built "
        "checkout:\n"
        + "\n".join(reads)
        + "\nGet them from the running shell instead. Restructure as needed; do not just rewrite the path.\n"
        "- Serving: `register_shell_module_routes(app)` from `imbue.app_sdk.shell_modules`, with its "
        "`SHELL_MODULE_ROUTE_KEY` entry in ROUTE_TABLE; a page imports them from `/_static/<name>` on its own origin.\n"
        "- Tests: point the SDK at a stand-in with `monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, url)` "
        "(`imbue.app_sdk.shell_client`); an unused port stands in for no shell.\n"
        "- Browser tests of the real files: take `url` from `app_manifest.testing.serving_built_shell_modules()`.\n"
        f'Setup and rules: {_CODE_REFERENCE} ("The shell page script").'
    )


def _undeclared_shell_build_uses(
    source_by_path: dict[str, str], packages: list[str], declaring: frozenset[str]
) -> list[str]:
    """Each use of the shell's build (``_SHELL_BUILD_USE``, as ``path:line: text``) outside a
    package that declares its tests need it. A file in no package counts: it has nowhere to
    declare it, and the gate builds first only for the full root suite, not a run of that file."""
    uses: list[str] = []
    for path, source in source_by_path.items():
        owners = [package for package in packages if path.startswith(f"{package}/")]
        if owners and max(owners, key=len) in declaring:
            continue
        uses.extend(
            f"{path}:{number}: {line.strip()}"
            for number, line in enumerate(source.splitlines(), start=1)
            if _SHELL_BUILD_USE.search(line)
        )
    return uses


def test_the_declaration_scan_flags_every_use_outside_a_declaring_package() -> None:
    use = "with serving_built_shell_modules() as url:"
    source_by_path = {
        "system/apps/notes/test_menu.py": use,
        "system/apps/notes/nested/pkg/test_page.py": use,
        "system/apps/digest/test_menu.py": use,
        "system/apps/sketch/test_frame.py": "with opened_frame_page(page, frame) as opened:",
        "system/test_root.py": use,
        "system/apps/notes/test_other.py": "assert True",
    }
    packages = [
        "system/apps/notes",
        "system/apps/notes/nested/pkg",
        "system/apps/digest",
        "system/apps/sketch",
    ]

    flagged = _undeclared_shell_build_uses(
        source_by_path, packages, frozenset({"system/apps/notes", "system/apps/digest"})
    )

    assert flagged == [
        "system/apps/notes/nested/pkg/test_page.py:1: " + use,
        "system/apps/sketch/test_frame.py:1: with opened_frame_page(page, frame) as opened:",
        "system/test_root.py:1: " + use,
    ]


def test_every_package_whose_tests_use_the_shells_build_declares_it() -> None:
    layout = load_repo_layout(_REPO_ROOT)
    packages = [
        str(package.directory)
        for package in (*layout.python_members, *layout.user_package_members)
    ]
    source_by_path = {
        relative: (_REPO_ROOT / relative).read_text(encoding="utf-8")
        for relative in _listed_files(
            frozenset({".py"}), _SHELL_BUILD_USE_EXEMPT_PREFIXES
        )
    }

    uses = _undeclared_shell_build_uses(
        source_by_path, packages, layout.shell_build_packages
    )

    assert not uses, (
        "These use the shell's build (serving_built_shell_modules or opened_frame_page) outside a "
        "package that declares its tests need it, so the test gate would not build it first in a "
        "tree that lacks it:\n"
        + "\n".join(uses)
        + "\nAdd to the package's pyproject.toml (move a file in no package into one):\n"
        f"[tool.{APP_MANIFEST_TOOL_TABLE}]\n{SHELL_BUILD_DECLARATION_KEY} = true"
    )
