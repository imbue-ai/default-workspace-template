"""Every user-built app gets the shell's two browser modules from the running shell, never from its build.

A page imports ``/_static/app_contract.js`` and ``/_static/context_menu.js``, which every app
serves from its own origin. The shell's frontend build writes them into a gitignored directory
of the shell's. An app that reads them from there, by a path relative to the repo root, serves
them only when it runs from the repo root of a checkout that has been built: its own suite,
which runs from the app's directory, and a fresh worktree find nothing. The app SDK's
``register_shell_module_routes`` fetches them from the running shell instead, and a test
points it at a stand-in for the shell through the SDK's ``MINDS_WORKSPACE_SERVER_URL``.

The user's own apps are held to this. An app installed from elsewhere is left as it came, and
a server that is not a Python package (a wrapped tool) has no SDK to reach for. The rest of that
directory, such as the page kit a themeable app serves from it, is not covered.
"""

import re
from pathlib import Path

from app_manifest.records import AppOrigin, app_directory_prefix, load_all_records
from workspace_bare_scripts import user_packages

_REPO_ROOT = Path(__file__).resolve().parents[1]
_APPS_DIRECTORY = "system/apps/"
_SKIPPED_DIRECTORIES = frozenset({".venv", "node_modules", "__pycache__"})
# The registry's names for the built modules.
_SHELL_MODULE_CONSTANT = re.compile(
    r"\bSHELL_(APP_CONTRACT_PATH|CONTEXT_MENU_PATH|MODULE_PATHS)\b"
)
_SHELL_BUILD_DIRECTORY = re.compile(r"system_interface/static")
# A module's full path in the build directory.
_SHELL_MODULE_BUILD_PATH = re.compile(
    r"system_interface/static\S*\b(app_contract|context_menu)\.js"
)
# A module named by its bare file name, as a set of the names served from the build directory
# names it. A page's import of ``"/_static/context_menu.js"`` is no bare name.
_SHELL_MODULE_FILE_NAME = re.compile(r"""["'](app_contract|context_menu)\.js["']""")
# A test standing in for the shell (replacing the SDK's fetch, or pointing the SDK at a server of
# its own), which reads the build directory only to answer for a module. An app's own code names
# the shell's URL setting to reach the shell, so only test code counts as a stand-in.
_SHELL_STAND_IN = re.compile(
    r"\b(fetch_from_shell|SHELL_URL_ENVIRONMENT_VARIABLE|MINDS_WORKSPACE_SERVER_URL)\b"
)
_TEST_HELPER_FILE_NAMES = frozenset({"conftest.py", "testing.py"})
_CODE_REFERENCE = ".agents/shared/references/apps/code.md"


def _user_app_directories() -> list[Path]:
    installed_apps = {
        app_directory_prefix(record)
        for record in load_all_records(_REPO_ROOT)
        if record.origin is AppOrigin.INSTALLED
    }
    return [
        _REPO_ROOT / relative
        for relative in user_packages.user_packages(_REPO_ROOT)
        if relative.startswith(_APPS_DIRECTORY) and relative not in installed_apps
    ]


def _python_files(directory: Path) -> list[Path]:
    paths: list[Path] = []
    for parent, dirnames, filenames in directory.walk():
        dirnames[:] = [name for name in dirnames if name not in _SKIPPED_DIRECTORIES]
        paths.extend(parent / name for name in filenames if name.endswith(".py"))
    return sorted(paths)


def _is_test_code(path: Path) -> bool:
    return (
        path.name.startswith("test_")
        or path.name.endswith("_test.py")
        or path.name in _TEST_HELPER_FILE_NAMES
    )


def _shell_module_read_lines(source: str, is_test_code: bool) -> list[tuple[int, str]]:
    """The numbered lines of ``source`` that read a shell module from the shell's build: a
    registry constant naming one, or the build directory in a file that names a module there or,
    in test code, stands in for the shell."""
    names_a_module = _SHELL_MODULE_FILE_NAME.search(source) is not None or (
        is_test_code and _SHELL_STAND_IN.search(source) is not None
    )
    return [
        (number, line)
        for number, line in enumerate(source.splitlines(), start=1)
        if _SHELL_MODULE_CONSTANT.search(line)
        or _SHELL_MODULE_BUILD_PATH.search(line)
        or (names_a_module and _SHELL_BUILD_DIRECTORY.search(line))
    ]


def test_the_scan_catches_each_read_of_a_module_and_skips_the_page_kit() -> None:
    build = '"system/apps/system_interface/imbue/system_interface/static/_static'
    reads_a_module = "\n".join(
        [
            "from app_manifest.registry import SHELL_MODULE_PATHS",
            "SHELL_MODULES = {path.name: path for path in SHELL_MODULE_PATHS}",
            f'CONTEXT_MENU = Path({build}/context_menu.js")',
            f'SHELL_STATIC = REPO_ROOT / {build}"',
            'SERVED_NAMES = {"app_contract.js", "workspace_theme.js"}',
            'PAGE = \'<script type="module" src="/_static/context_menu.js"></script>\'',
        ]
    )
    serves_the_page_kit = "\n".join(
        [
            f'SHELL_STATIC = REPO_ROOT / {build}"',
            'SERVED_NAMES = {"workspace_theme.js"}',
            'PAGE = \'<script type="module" src="/_static/context_menu.js"></script>\'',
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
    # A themeable app's server, which reaches the shell by its URL setting and serves the page kit.
    reaches_the_shell_and_serves_the_page_kit = "\n".join(
        [
            f'SHELL_STATIC = REPO_ROOT / {build}"',
            'SHELL_URL = os.environ.get("MINDS_WORKSPACE_SERVER_URL", "http://127.0.0.1:8000")',
            'SERVED_NAMES = {"workspace_theme.js"}',
        ]
    )

    flagged = [
        number
        for number, _ in _shell_module_read_lines(reads_a_module, is_test_code=False)
    ]
    assert flagged == [1, 2, 3, 4]
    for stand_in in (replaces_the_fetch, serves_the_build):
        assert [
            number
            for number, _ in _shell_module_read_lines(stand_in, is_test_code=True)
        ] == [1]
    assert _shell_module_read_lines(serves_the_page_kit, is_test_code=True) == []
    assert (
        _shell_module_read_lines(
            reaches_the_shell_and_serves_the_page_kit, is_test_code=False
        )
        == []
    )


def test_no_user_app_reads_the_shells_build() -> None:
    reads: list[str] = []
    for directory in _user_app_directories():
        for path in _python_files(directory):
            for number, line in _shell_module_read_lines(
                path.read_text(), is_test_code=_is_test_code(path)
            ):
                reads.append(f"{path.relative_to(_REPO_ROOT)}:{number}: {line.strip()}")

    assert not reads, (
        "These user-built apps read the shell's browser modules (app_contract.js, context_menu.js) "
        "from the shell's gitignored build, by path:\n"
        + "\n".join(reads)
        + "\nThe goal is that the app gets them from the running shell through the app SDK, so it "
        "serves them wherever it runs and its suite passes in any checkout, a fresh worktree included. "
        "Restructure the app to reach that goal, even where it takes more than a one-line edit; do not "
        "rewrite the path to slip past this check.\n"
        "- A route serving the modules from the build: delete it and call "
        "`register_shell_module_routes(app)` from `imbue.app_sdk.shell_modules`, with its "
        "`SHELL_MODULE_ROUTE_KEY` entry in the app's ROUTE_TABLE, as a scaffolded app does; an app "
        "with no SDK yet gets it the scaffold's way, a dependency on app-schema by path.\n"
        "- A test of those routes: point the SDK at a stand-in for the shell with "
        "`monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, url)`, the name from "
        "`imbue.app_sdk.shell_client`; an unused loopback port stands in for no shell.\n"
        "- A browser test of the real modules, such as the right-click menu: take `url` from "
        "`with serving_built_shell_modules() as url:`, from "
        '`app_manifest.testing` ("app-manifest[testing]" in the dev group, with '
        '`app-manifest = { path = "../../libs/app_manifest", editable = true }` under [tool.uv.sources]). '
        "It serves this checkout's build and fails, naming the command that builds it, when that is missing.\n"
        f"{_CODE_REFERENCE} ('The shell page script') has the rules."
    )
