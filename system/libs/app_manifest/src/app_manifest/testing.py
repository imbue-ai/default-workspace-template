import base64
import hashlib
import html
import json
import os
import re
import subprocess
import threading
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Final

import pytest
from loguru import logger
from playwright.sync_api import Page
from werkzeug.serving import make_server
from werkzeug.test import TestResponse
from werkzeug.wrappers import Request
from werkzeug.wrappers import Response

from app_manifest.primitives import AppName
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.records import RecordReference
from app_manifest.records import write_record
from app_manifest.registry import SHELL_APP_CONTRACT_PATH
from app_manifest.registry import SHELL_STATIC_FILE_PATHS
from app_manifest.selection import ALWAYS_RUN_GUARDS
from app_manifest.workspace_graph import APP_MANIFEST_TOOL_TABLE
from app_manifest.workspace_graph import SHELL_BUILD_DECLARATION_KEY

APP_ICON_MARKUP: Final[str] = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 2h20v20H2z"/></svg>'
)

# The port a test's app record carries; nothing in these tests listens on it.
_RECORD_PORT: Final[int] = 8080

# A git command against a freshly made temp repository is instant; anything near this is a hang.
_GIT_TIMEOUT_SECONDS: Final[float] = 30.0

# The app the scope and CLI tests build a workspace around.
NEWS_MANIFEST: Final[str] = """
name = "news"
display_name = "News"
icon = "icon.svg"

[[references]]
path = ".agents/skills/news-refresh"
note = "Fetches stories on a schedule; calls POST /api/ingest"

[[references]]
path = "system/scripts/run_news.sh"

[scope]
exclude = ["docs/generated/**", "data/**"]
"""


@contextmanager
def captured_warnings() -> Generator[list[str]]:
    """The messages logged at warning level or above while the block runs."""
    captured: list[str] = []
    sink_id = logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        yield captured
    finally:
        logger.remove(sink_id)


def write_app_manifest(repo_root: Path, package: str, body: str, is_icon_written: bool) -> Path:
    """Create ``<repo_root>/system/apps/<package>/app.toml`` (and its icon) with ``body``."""
    app_directory = repo_root / "system" / "apps" / package
    app_directory.mkdir(parents=True, exist_ok=True)
    if is_icon_written:
        (app_directory / "icon.svg").write_text(APP_ICON_MARKUP, encoding="utf-8")
    manifest_path = app_directory / "app.toml"
    manifest_path.write_text(body, encoding="utf-8")
    return manifest_path


def write_app_record(repo_root: Path, name: str, package: str, references: Mapping[str, str]) -> Path:
    """Create the record that makes ``system/apps/<package>`` a user app the workspace built, listing
    each of ``references`` (a repo-relative path and its note) as something that uses the app."""
    record = AppRecord(
        name=AppName(name),
        package=package,
        port=_RECORD_PORT,
        origin=AppOrigin.LOCAL,
        references=tuple(RecordReference(path=path, note=note) for path, note in references.items()),
    )
    return write_record(repo_root, record)


def write_app_skill(repo_root: Path, package: str, skill: str) -> Path:
    """Create a skill the app in ``system/apps/<package>`` carries, and the link ``app-install``
    generates for it in the skills directory; returns the link."""
    write_repo_file(repo_root, f"system/apps/{package}/skills/{skill}/SKILL.md", f"# {skill}\n")
    link = repo_root / ".agents" / "skills" / skill
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(f"../../system/apps/{package}/skills/{skill}")
    return link


def write_supervisord_conf(repo_root: Path, section_names: Sequence[str]) -> Path:
    """Create a ``system/supervisord.conf`` holding one empty block per named section."""
    conf_path = repo_root / "system" / "supervisord.conf"
    conf_path.parent.mkdir(parents=True, exist_ok=True)
    blocks = "".join(f"[{section_name}]\ncommand=/bin/true\n\n" for section_name in section_names)
    conf_path.write_text(blocks, encoding="utf-8")
    return conf_path


def write_supervisord_dropin(repo_root: Path, file_stem: str, section_names: Sequence[str]) -> Path:
    """Create a ``system/supervisord.conf.d/<stem>.conf`` holding one empty block per section."""
    conf_path = repo_root / "system" / "supervisord.conf.d" / f"{file_stem}.conf"
    conf_path.parent.mkdir(parents=True, exist_ok=True)
    blocks = "".join(f"[{section_name}]\ncommand=/bin/true\n\n" for section_name in section_names)
    conf_path.write_text(blocks, encoding="utf-8")
    return conf_path


def write_repo_file(repo_root: Path, relative_path: str, content: str) -> Path:
    """Create a file at a repo-relative path, making the directories above it."""
    file_path = repo_root / relative_path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")
    return file_path


def run_git(repo_root: Path, arguments: Sequence[str]) -> str:
    """Run a git command in ``repo_root``, raising CalledProcessError on failure."""
    completed = subprocess.run(
        ["git", "-C", str(repo_root), *arguments],
        check=True,
        capture_output=True,
        text=True,
        timeout=_GIT_TIMEOUT_SECONDS,
    )
    return completed.stdout


def init_git_repository(repo_root: Path) -> None:
    """Make ``repo_root`` a git repository with a committer identity, on a branch named main."""
    repo_root.mkdir(parents=True, exist_ok=True)
    run_git(repo_root, ("init", "-q", "--initial-branch=main"))
    run_git(repo_root, ("config", "user.email", "app-manifest-test@example.invalid"))
    run_git(repo_root, ("config", "user.name", "app manifest test"))


def commit_everything(repo_root: Path, message: str) -> str:
    """Stage and commit the whole tree, returning the new commit's full sha."""
    run_git(repo_root, ("add", "-A"))
    run_git(repo_root, ("commit", "-q", "-m", message))
    return run_git(repo_root, ("rev-parse", "HEAD")).strip()


def commit_everything_at(repo_root: Path, message: str, committed_at: datetime) -> str:
    """Stage and commit the whole tree as if at ``committed_at``, returning the new commit's full sha."""
    run_git(repo_root, ("add", "-A"))
    stamp = committed_at.isoformat()
    subprocess.run(
        ["git", "-C", str(repo_root), "commit", "-q", "-m", message],
        check=True,
        capture_output=True,
        text=True,
        timeout=_GIT_TIMEOUT_SECONDS,
        env={**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp},
    )
    return run_git(repo_root, ("rev-parse", "HEAD")).strip()


def commit_changes(repo_root: Path, changes: Mapping[str, str], message: str) -> str:
    """Write each repo-relative file with its content and commit them, returning the new sha."""
    for relative_path, content in changes.items():
        write_repo_file(repo_root, relative_path, content)
    return commit_everything(repo_root, message)


def merge_branch(repo_root: Path, branch: str, changes: Mapping[str, str], merge_message: str) -> str:
    """Commit ``changes`` on a new ``branch`` and merge it into ``main`` with ``merge_message``, as a lead merges a
    worker's branch; returns the merge's full sha."""
    run_git(repo_root, ("checkout", "-q", "-b", branch))
    commit_changes(repo_root, changes, f"Work on {branch}")
    run_git(repo_root, ("checkout", "-q", "main"))
    run_git(repo_root, ("merge", "-q", "--no-ff", "-m", merge_message, branch))
    return run_git(repo_root, ("rev-parse", "HEAD")).strip()


def build_news_workspace(repo_root: Path) -> Path:
    """A repo-shaped tree holding the news app, everything it references, and a supervisord conf."""
    manifest_path = write_app_manifest(repo_root, "news", NEWS_MANIFEST, is_icon_written=True)
    write_repo_file(repo_root, "system/apps/news/runner.py", "ROUTES = ('/api/ingest',)\n")
    write_repo_file(repo_root, ".agents/skills/news-refresh/SKILL.md", "# refresh\n")
    write_repo_file(repo_root, "system/scripts/run_news.sh", "#!/bin/sh\nexit 0\n")
    write_supervisord_conf(repo_root, ("program:news", "program:news-fetcher", "program:files"))
    return manifest_path


_SELECTION_ROOT_PYPROJECT: Final[str] = """
[project]
name = "workspace"
version = "0.1.0"

[tool.uv.workspace]
members = ["system/libs/*", "system/apps/*"]
exclude = ["system/libs/ui"]

[tool.pytest.ini_options]
addopts = ["--ignore=system/apps/chat"]
"""

_NOTES_MANIFEST: Final[str] = """
name = "notes"
display_name = "Notes"
icon = "icon.svg"

[[references]]
path = "system/scripts/run_notes.sh"
"""


def _python_package(repo_root: Path, directory: str, name: str, dependencies: Sequence[str]) -> None:
    listed = ", ".join(f'"{dependency}"' for dependency in dependencies)
    module = name.replace("-", "_")
    write_repo_file(
        repo_root,
        f"{directory}/pyproject.toml",
        f'[project]\nname = "{name}"\ndependencies = [{listed}]\n\n'
        f'[tool.hatch.build.targets.wheel]\npackages = ["src/{module}"]\n',
    )
    write_repo_file(repo_root, f"{directory}/src/{module}/__init__.py", "")
    write_repo_file(repo_root, f"{directory}/src/{module}/core.py", "VALUE = 1\n")
    write_repo_file(repo_root, f"{directory}/src/{module}/core_test.py", "def test_value() -> None:\n    pass\n")


def build_selection_workspace(repo_root: Path) -> None:
    """A committed repo shaped like the workspace, for the test selection: a shared library
    (``corelib``) that another library (``midlib``) and the chat app depend on, an app
    (``notes``) that depends on ``midlib`` and references a script, the chat app as its own
    pytest root with a browser test and a frontend, the shared ``ui`` npm library that
    frontend depends on, a flat script and its test, a skill, the repo guards, and the check
    that every supervisord block names its OOM band. The shell's modules and page kit are built,
    and ignored by git, as in the live workspace; ``remove_shell_modules`` makes it a fresh
    worktree."""
    init_git_repository(repo_root)
    write_repo_file(repo_root, "pyproject.toml", _SELECTION_ROOT_PYPROJECT)
    write_repo_file(repo_root, ".gitignore", f"{SHELL_APP_CONTRACT_PATH.parent.parent}/\n")
    for built_path in SHELL_STATIC_FILE_PATHS:
        write_repo_file(repo_root, str(built_path), "export {};\n")
    write_repo_file(repo_root, "conftest.py", "")
    write_repo_file(repo_root, "README.md", "# workspace\n")
    write_repo_file(repo_root, "docs/guide.md", "# guide\n")

    # Python packages
    _python_package(repo_root, "system/libs/corelib", "corelib", ())
    _python_package(repo_root, "system/libs/midlib", "midlib", ("corelib>=0.1",))
    _python_package(repo_root, "system/apps/notes", "notes", ("midlib",))
    write_app_manifest(repo_root, "notes", _NOTES_MANIFEST, is_icon_written=True)
    write_repo_file(repo_root, "system/scripts/run_notes.sh", "#!/bin/sh\n")

    # The chat app: its own pytest root, with a browser test and a type-check ratchet
    write_repo_file(
        repo_root,
        "system/apps/chat/pyproject.toml",
        '[project]\nname = "chat"\ndependencies = ["corelib"]\n\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["imbue"]\n\n'
        '[tool.pytest.ini_options]\naddopts = ["--cov=imbue.chat", "-m", "not browser and not real_claude"]\n',
    )
    write_repo_file(repo_root, "system/apps/chat/imbue/chat/__init__.py", "")
    write_repo_file(repo_root, "system/apps/chat/imbue/chat/server.py", "PORT = 1\n")
    write_repo_file(repo_root, "system/apps/chat/imbue/chat/server_test.py", "def test_port() -> None:\n    pass\n")
    write_repo_file(
        repo_root,
        "system/apps/chat/imbue/chat/test_e2e.py",
        "import pytest\n\npytestmark = pytest.mark.browser\n\n\ndef test_page() -> None:\n    pass\n",
    )
    write_repo_file(
        repo_root, "system/apps/chat/imbue/chat/test_ratchets.py", "def test_no_type_errors() -> None:\n    pass\n"
    )

    # The npm workspace
    write_repo_file(
        repo_root,
        "system/package.json",
        json.dumps({"name": "frontends", "workspaces": ["libs/ui", "apps/chat/frontend"]}),
    )
    write_repo_file(
        repo_root,
        "system/libs/ui/package.json",
        json.dumps(
            {
                "name": "@workspace/ui",
                "scripts": {
                    "test": "vitest run",
                    "lint": "eslint src/",
                    "format:check": "prettier --check src",
                    "typecheck": "tsc --noEmit",
                },
            }
        ),
    )
    write_repo_file(repo_root, "system/libs/ui/src/index.ts", "export const x = 1;\n")
    write_repo_file(
        repo_root,
        "system/apps/chat/frontend/package.json",
        json.dumps(
            {
                "name": "chat-frontend",
                "dependencies": {"@workspace/ui": "0.1.0"},
                "scripts": {
                    "build": "tsc --noEmit && vite build",
                    "test": "vitest run",
                    "lint": "eslint src/",
                    "format:check": "prettier --check src",
                    "typecheck": "tsc --noEmit",
                },
            }
        ),
    )
    write_repo_file(repo_root, "system/apps/chat/frontend/src/main.ts", "export {};\n")

    # Flat scripts, a skill, and the repo guards
    write_repo_file(repo_root, "system/scripts/forward_port.py", "PORT = 1\n")
    write_repo_file(repo_root, "system/scripts/forward_port_test.py", "def test_port() -> None:\n    pass\n")
    for guard in ALWAYS_RUN_GUARDS:
        write_repo_file(repo_root, guard, "def test_guard() -> None:\n    pass\n")
    write_repo_file(repo_root, "system/test_layout.py", "def test_layout() -> None:\n    pass\n")
    write_repo_file(
        repo_root,
        "system/services/oom_priority/bin/oom_tag_service_test.py",
        "def test_every_program_has_a_band() -> None:\n    pass\n",
    )
    write_repo_file(repo_root, ".agents/skills/refresh/SKILL.md", "# refresh\n")
    write_repo_file(repo_root, ".agents/skills/refresh/scripts/refresh.py", "VALUE = 1\n")
    write_repo_file(
        repo_root, ".agents/skills/refresh/scripts/refresh_test.py", "def test_refresh() -> None:\n    pass\n"
    )
    commit_everything(repo_root, "workspace")


# Where this file sits in a checkout, which a user-built app's environment installs app-manifest from, by path and editable.
_PATH_IN_CHECKOUT: Final[Path] = Path("system/libs/app_manifest/src/app_manifest/testing.py")
_THIS_FILE: Final[Path] = Path(__file__).resolve()
_SHELL_FILE_PATH_BY_ROUTE: Final[Mapping[str, Path]] = {
    f"/_static/{path.name}": path for path in SHELL_STATIC_FILE_PATHS
}
_CONTENT_TYPE_BY_SUFFIX: Final[Mapping[str, str]] = {".js": "text/javascript", ".css": "text/css"}


def _read_built_shell_files() -> dict[str, bytes]:
    """Each of the shell's browser-side files (its two modules and the page kit) by its route, read from this
    checkout's build; fails the test, naming what to do, when app-manifest is not installed from a checkout or the
    build is missing."""
    if _THIS_FILE.parts[-len(_PATH_IN_CHECKOUT.parts) :] != _PATH_IN_CHECKOUT.parts:
        pytest.fail(
            f"app_manifest.testing is imported from {_THIS_FILE}, not from a checkout, so it cannot find "
            "the checkout's build of the shell. Install app-manifest editable from the checkout: "
            '`app-manifest = { path = "../../libs/app_manifest", editable = true }` under [tool.uv.sources].'
        )
    checkout_root = _THIS_FILE.parents[len(_PATH_IN_CHECKOUT.parts) - 1]
    missing = [
        str(checkout_root / path)
        for path in _SHELL_FILE_PATH_BY_ROUTE.values()
        if not (checkout_root / path).is_file()
    ]
    if missing:
        pytest.fail(
            f"the shell's frontend is not built in this checkout: no {', '.join(missing)}. Build it from "
            f"{checkout_root} with `uv run --no-sync app-manifest ensure-frontends`. The test gate's select-tests "
            "runs it in a checkout that lacks the build before the suite of a package that declares its tests need "
            f"it: `{SHELL_BUILD_DECLARATION_KEY} = true` under `[tool.{APP_MANIFEST_TOOL_TABLE}]` in its pyproject.toml."
        )
    return {route: (checkout_root / path).read_bytes() for route, path in _SHELL_FILE_PATH_BY_ROUTE.items()}


@contextmanager
def serving_shell_files(source_by_route: Mapping[str, bytes]) -> Generator[str]:
    """A stand-in for the workspace shell on a free loopback port: it answers a GET of each route in
    ``source_by_route`` (``/_static/<name>``) with its bytes, typed by the name's suffix as the shell types them, and
    404 for anything else. Yields its URL, which the test points the app SDK at through the SDK's own setting:
    ``monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, url)``, with the name from ``imbue.app_sdk.shell_client``.
    Fails the test when a route's suffix is not one the shell serves."""
    untyped = [route for route in source_by_route if Path(route).suffix not in _CONTENT_TYPE_BY_SUFFIX]
    if untyped:
        pytest.fail(f"the shell serves no file like {untyped}: only {sorted(_CONTENT_TYPE_BY_SUFFIX)} files")
    answer_by_route = {
        route: (source, _CONTENT_TYPE_BY_SUFFIX[Path(route).suffix]) for route, source in source_by_route.items()
    }

    @Request.application
    def answer(request: Request) -> Response:
        if request.path not in answer_by_route:
            return Response("Not found", status=404)
        source, content_type = answer_by_route[request.path]
        return Response(source, mimetype=content_type)

    server = make_server("127.0.0.1", 0, answer, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@contextmanager
def serving_built_shell_modules() -> Generator[str]:
    """``serving_shell_files`` answering with this checkout's build of each of the shell's modules and page kit
    files, for a browser test of an app's real shell files such as its right-click menu or the page kit. Reads the
    build before serving, and fails the test there, naming the build to run, when it is missing."""
    with serving_shell_files(_read_built_shell_files()) as url:
        yield url


_SHELL_STAND_IN_TEMPLATE: Final[str] = """<!doctype html>
<html>
<body style="margin: 0">
<iframe id="app" src="__FRAME_URL__" style="width: 1000px; height: 700px; border: 0"></iframe>
<script>
  window.shellMessages = [];
  const frame = document.getElementById("app");
  window.shellId = "stand-in-shell";
  const greet = () => frame.contentWindow.postMessage({
    type: "shell:handshake",
    shellId: window.shellId,
    clientId: "client-stand-in",
    windowId: "window-stand-in",
    desktopId: "desktop-stand-in",
    app: "stand-in",
    path: "/",
    canReportBug: __CAN_REPORT_BUG__,
  }, "*");
  frame.addEventListener("load", greet);
  window.greet = greet;
  // Settles the frame's latest shell:ask-agent as the shell does once the chat opened or could not.
  window.answerAskAgent = (outcome) => {
    const asked = window.shellMessages.filter((message) => message.type === "shell:ask-agent").at(-1);
    frame.contentWindow.postMessage({ type: "shell:ask-agent-result", requestId: asked.requestId, ...outcome }, "*");
  };
  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow) return;
    window.shellMessages.push(event.data);
    if (event.data?.type === "shell:capabilities") greet();
  });
</script>
</body>
</html>
"""


# An init script for a browser context (``add_init_script``) that counts the shell handshakes each frame receives, in
# ``window.shellHandshakes``. It listens before any of the page's own scripts, so once a frame's count has moved, the
# page there has handled the handshake too: what it hides for want of a shell is hidden for that reason.
SHELL_HANDSHAKE_COUNTER_SCRIPT: Final[str] = """
window.shellHandshakes = 0;
window.addEventListener("message", (event) => {
  if (event.source === window.parent && event.data?.type === "shell:handshake") window.shellHandshakes += 1;
});
"""


def shell_stand_in_page(frame_url: str, can_report_bug: bool) -> str:
    """A page standing in for the workspace shell around one app page: it frames ``frame_url``, greets the frame with
    a ``shell:handshake`` on every load and in answer to each ``shell:capabilities``, as the shell does, saying
    ``can_report_bug`` and one ``shellId``, keeps every message the frame posts in ``window.shellMessages``, answers a
    ``shell:ask-agent`` when a test calls ``answer_ask_agent``, and greets again when a test calls
    ``resend_shell_handshake``."""
    return _SHELL_STAND_IN_TEMPLATE.replace("__FRAME_URL__", html.escape(frame_url)).replace(
        "__CAN_REPORT_BUG__", json.dumps(can_report_bug)
    )


def answer_ask_agent(page: Page, outcome: Mapping[str, object]) -> None:
    """Answer the framed page's latest ``shell:ask-agent`` with ``outcome`` (``{"isOpened": True}``, or
    ``{"isOpened": False, "failure": {...}}``), as the shell does, through the ``shell_stand_in_page`` loaded in
    ``page``."""
    page.evaluate("(outcome) => window.answerAskAgent(outcome)", dict(outcome))


def resend_shell_handshake(page: Page, shell_id: str | None = None) -> None:
    """Greet the framed page again, as the shell does when something about the window changes (the same
    ``shellId``), or, given another ``shell_id``, as a shell that started again does."""
    page.evaluate("(shellId) => { if (shellId !== null) window.shellId = shellId; window.greet(); }", shell_id)


def shell_messages(page: Page, message_type: str) -> list[dict[str, object]]:
    """The messages of ``message_type`` the framed page has posted to the ``shell_stand_in_page`` loaded in ``page``."""
    return [message for message in page.evaluate("window.shellMessages") if message["type"] == message_type]


def declare_root_dependency(repo_root: Path, name: str) -> None:
    """Make the selection workspace's root project depend on the member ``name``."""
    root_pyproject = repo_root / "pyproject.toml"
    root_pyproject.write_text(
        root_pyproject.read_text().replace('version = "0.1.0"\n', f'version = "0.1.0"\ndependencies = ["{name}"]\n', 1)
    )


def declare_shell_build(repo_root: Path, package_directory: str) -> None:
    """Declare in the selection workspace's package at ``package_directory`` that its tests need the shell's
    build, and commit it."""
    pyproject = repo_root / package_directory / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text() + f"\n[tool.{APP_MANIFEST_TOOL_TABLE}]\n{SHELL_BUILD_DECLARATION_KEY} = true\n"
    )
    commit_everything(repo_root, f"{package_directory}'s tests need the shell's build")


def remove_shell_modules(repo_root: Path) -> None:
    """Delete the shell's built modules and page kit, as a fresh worktree lacks them."""
    for built_path in SHELL_STATIC_FILE_PATHS:
        (repo_root / built_path).unlink()


def selection_lock(requests_version: str) -> str:
    """A uv.lock for the selection workspace in which corelib depends on requests."""
    return f"""
version = 1

[[package]]
name = "workspace"
version = "0.1.0"
source = {{ virtual = "." }}

[[package]]
name = "corelib"
version = "0.1.0"
source = {{ editable = "system/libs/corelib" }}
dependencies = [{{ name = "requests" }}]

[[package]]
name = "midlib"
version = "0.1.0"
source = {{ editable = "system/libs/midlib" }}
dependencies = [{{ name = "corelib" }}]

[[package]]
name = "notes"
version = "0.1.0"
source = {{ editable = "system/apps/notes" }}
dependencies = [{{ name = "midlib" }}]

[[package]]
name = "chat"
version = "0.1.0"
source = {{ editable = "system/apps/chat" }}
dependencies = [{{ name = "corelib" }}]

[[package]]
name = "requests"
version = "{requests_version}"
source = {{ registry = "https://pypi.org/simple" }}
"""


def assert_document_policy_admits_page(response: TestResponse) -> None:
    """Fail unless ``response`` is an HTML page under the document policy that admits each of its inline scripts.

    The hashes are recomputed here from the page as served, independently of the production code, so the
    assertion holds exactly when a browser enforcing the header would run the page's own scripts.
    """
    assert response.mimetype == "text/html", response.mimetype
    policy = response.headers["Content-Security-Policy"]
    assert policy.startswith("default-src 'self'; "), policy
    page = response.get_data(as_text=True)
    for attributes, body in re.findall(r"<script\b([^>]*)>(.*?)</script>", page, re.IGNORECASE | re.DOTALL):
        if not body or re.search(r"(?<![\w-])src\s*=", attributes, re.IGNORECASE):
            continue
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii")
        assert f"'sha256-{digest}'" in policy, (body[:80], policy)
