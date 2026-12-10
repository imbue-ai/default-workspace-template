"""A preview's whole lifecycle through the real shared substrate and the real registry.

Run via: ``uv run --no-sync pytest .agents/skills/update-app/python/update_app_skill/test_preview_app_lifecycle.py``

``preview_app_test.py`` pins the exact boots this script asks the shared
``serve_isolated_instance`` for; here nothing stands in for it. A fixture app is
booted from a worktree with its manifest's ``[preview]`` table, rebuilt and
refreshed, and torn down, so a change to the shared substrate's parameters, its
state file, or its registrations that ``preview_app.py`` has not kept up with fails
here even though both modules' own suites still pass.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from agents_shared.testing import add_linked_worktree
from workspace_layout.answers import DesktopsListing
from workspace_layout.shell_url import DESKTOPS_ROUTE, ENV_SHELL_URL
from workspace_layout.testing import LoopbackShell, fake_desktop, fake_window

from update_app_skill import preview_app as mod

# The shared script gives each health wait up to 60 one-second attempts, and this test
# waits three times: the instance and its wrapper page at ``up``, the instance at ``refresh``.
_LIFECYCLE_TIMEOUT_SECONDS = 180

# The preview's --copy refuses a copy that would leave the disk under its reserve, and
# in a workspace pytest's temp root is the small RAM-backed /tmp, so the live repo whose
# data gets copied sits on disk, where a real workspace's copies land.
_DISK_TEMP_ROOT = Path("/var/tmp")

_PREVIEW_WINDOW = "win-0000000000000001"
_PREVIEW_WINDOW_CLOSE_ROUTE = f"{DESKTOPS_ROUTE}/home/windows/{_PREVIEW_WINDOW}/close"

_ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 2h20v20H2z"/></svg>'

_MANIFEST = """
name = "fixture"
display_name = "Fixture"
icon = "icon.svg"

[preview]
command = ["python3", "system/apps/fixture/serve.py"]
env = {FIXTURE_PORT = "{port:main}", FIXTURE_DATA_DIR = "{copy:data}"}
copies = {data = "data/.apps/fixture"}
health_path = "/health"
"""

_WORKTREE_PYPROJECT = """
[project]
name = "fixture-worktree"
version = "0"
requires-python = ">=3.11"
dependencies = []

[tool.uv]
package = false
"""

# Reads its build once at boot, so only a re-boot shows a rebuild; and writes into its
# data directory, which a preview must only ever see as a copy.
_SERVER = """
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

data_dir = Path(os.environ["FIXTURE_DATA_DIR"])
build = Path("system/apps/fixture/build.txt").read_text()
(data_dir / "written-by-preview.txt").write_text("preview")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(
            {"build": build, "greeting": (data_dir / "greeting.txt").read_text(), "pid": os.getpid()}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


ThreadingHTTPServer(("127.0.0.1", int(os.environ["FIXTURE_PORT"])), Handler).serve_forever()
"""


def _get(url: str) -> dict[str, object]:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read())


def _registered_rows(registry: Path) -> dict[str, dict[str, object]]:
    if not registry.exists():
        return {}
    return {
        row["name"]: row for row in tomllib.loads(registry.read_text()).get("apps", [])
    }


def _write_fixture_checkout(root: Path) -> Path:
    """A checkout at ``root`` holding the fixture app; returns the app's directory."""
    app_dir = root / "system" / "apps" / "fixture"
    app_dir.mkdir(parents=True)
    (app_dir / "app.toml").write_text(_MANIFEST)
    (app_dir / "icon.svg").write_text(_ICON)
    (app_dir / "serve.py").write_text(_SERVER)
    (app_dir / "build.txt").write_text("first build")
    # A real worktree is a checkout of the repo's locked project, which the preview syncs
    # --frozen before running the app from its venv.
    (root / "pyproject.toml").write_text(_WORKTREE_PYPROJECT)
    subprocess.run(["uv", "lock", "--offline"], cwd=root, check=True)
    return app_dir


@pytest.fixture
def shell_showing_the_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[LoopbackShell]:
    """A shell with the preview's window open on a desktop."""
    listing = DesktopsListing(
        desktops=(
            fake_desktop(
                "home", [fake_window(_PREVIEW_WINDOW, "fixture-preview", "/")]
            ),
        )
    )
    with LoopbackShell(
        get_answers={DESKTOPS_ROUTE: (200, listing.model_dump(mode="json"))},
        post_answers={_PREVIEW_WINDOW_CLOSE_ROUTE: (204, "")},
    ) as shell:
        monkeypatch.setenv(ENV_SHELL_URL, shell.url)
        yield shell


@pytest.fixture
def repo_root_on_disk() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(
        prefix="preview-lifecycle-", dir=_DISK_TEMP_ROOT
    ) as directory:
        yield Path(directory) / "live"


@pytest.mark.timeout(_LIFECYCLE_TIMEOUT_SECONDS)
def test_a_preview_boots_from_its_manifest_refreshes_a_rebuild_in_place_and_tears_down(
    tmp_path: Path,
    repo_root_on_disk: Path,
    shell_showing_the_preview: LoopbackShell,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = repo_root_on_disk
    live_data = repo_root / "data" / ".apps" / "fixture"
    live_data.mkdir(parents=True)
    (live_data / "greeting.txt").write_text("from the live data")
    registry = tmp_path / "apps.toml"
    monkeypatch.setenv("MINDS_APPS_FILE", str(registry))

    worktree = tmp_path / "worktree"
    app_dir = _write_fixture_checkout(worktree)

    repo_args = ["--repo-root", str(repo_root)]
    assert (
        mod.main(["up", "--app", "fixture", "--worktree", str(worktree), *repo_args])
        == 0
    )
    try:
        url = mod.live_preview_url(repo_root, "fixture")
        assert url is not None
        first = _get(url)
        assert first["build"] == "first build"
        assert first["greeting"] == "from the live data"
        assert not (live_data / "written-by-preview.txt").exists()
        rows = _registered_rows(registry)
        assert rows["fixture-preview-app"]["url"] == url.replace(
            "127.0.0.1", "localhost"
        )
        assert rows["fixture-preview-app"]["internal"] is True
        assert rows["fixture-preview"]["display_name"] == "Preview \u00b7 Fixture"

        (app_dir / "build.txt").write_text("second build")
        assert _get(url)["build"] == "first build"
        assert mod.main(["refresh", "--app", "fixture", *repo_args]) == 0
        second = _get(url)
        assert second["build"] == "second build"
        assert second["pid"] != first["pid"]
    finally:
        refused_code = mod.main(["down", "--app", "fixture", *repo_args])
        is_live_after_refusal = mod.live_preview_url(repo_root, "fixture") is not None
        down_code = mod.main(
            ["down", "--app", "fixture", "--close-windows", *repo_args]
        )

    assert refused_code == 1
    assert is_live_after_refusal
    assert down_code == 0
    assert shell_showing_the_preview.posted == [(_PREVIEW_WINDOW_CLOSE_ROUTE, {})]
    with pytest.raises(urllib.error.URLError):
        _get(url)
    assert (
        _registered_rows(registry)
        .keys()
        .isdisjoint({"fixture-preview-app", "fixture-preview"})
    )
    assert mod.live_preview_url(repo_root, "fixture") is None


@pytest.mark.timeout(_LIFECYCLE_TIMEOUT_SECONDS)
def test_a_private_instance_booted_from_a_worktree_runs_over_the_live_data_and_registers_no_window(
    tmp_path: Path, repo_root_on_disk: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = repo_root_on_disk
    _write_fixture_checkout(live)
    worktree = live.parent / "worktree"
    add_linked_worktree(live, worktree)
    live_data = live / "data" / ".apps" / "fixture"
    live_data.mkdir(parents=True)
    (live_data / "greeting.txt").write_text("from the live data")
    registry = tmp_path / "apps.toml"
    monkeypatch.setenv("MINDS_APPS_FILE", str(registry))

    worktree_args = ["--worktree", str(worktree), "--repo-root", str(worktree)]
    assert mod.main(["up", "--app", "fixture", *worktree_args]) == 1
    assert mod.main(["up", "--app", "fixture", "--private", *worktree_args]) == 0
    try:
        url = mod.live_preview_url(worktree, "fixture")
        assert url is not None
        assert _get(url)["greeting"] == "from the live data"
        assert not (live_data / "written-by-preview.txt").exists()
        assert _registered_rows(registry) == {}
    finally:
        down_code = mod.main(["down", "--app", "fixture", "--repo-root", str(worktree)])

    assert down_code == 0
    assert mod.live_preview_url(worktree, "fixture") is None
