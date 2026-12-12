import json
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from app_manifest.errors import FrontendPreparationError
from app_manifest.frontends import InstallAction
from app_manifest.frontends import ensure_frontends
from app_manifest.testing import commit_everything
from app_manifest.testing import init_git_repository
from app_manifest.testing import run_git
from app_manifest.testing import write_repo_file

_STAMP = "apps/notes/static/.source-tree-hash"
_MNGR_ASSETS_MARKER = "system/vendor/mngr-assets/.commit"
_PREBUILD = ("npm", "run", "prebuild")
_BUILD = ("npm", "run", "build")
_POSTBUILD = (
    "git rev-parse HEAD:./ HEAD:../../../package-lock.json > ../static/.source-tree-hash 2>/dev/null "
    "|| rm -f ../static/.source-tree-hash"
)


def _lockfile(version: str) -> str:
    return json.dumps(
        {
            "packages": {
                "": {"workspaces": ["apps/*/frontend"]},
                "node_modules/left-pad": {"version": version, "resolved": f"https://registry/left-pad-{version}.tgz"},
            }
        }
    )


def _write_workspace(repo_root: Path, version: str) -> None:
    init_git_repository(repo_root)
    write_repo_file(repo_root, "system/package.json", json.dumps({"workspaces": ["apps/*/frontend"]}))
    write_repo_file(repo_root, "system/package-lock.json", _lockfile(version))
    write_repo_file(
        repo_root,
        "system/apps/notes/frontend/package.json",
        json.dumps({"name": "notes-frontend", "scripts": {"build": "vite build", "postbuild": _POSTBUILD}}),
    )
    write_repo_file(repo_root, "system/apps/notes/frontend/src/main.ts", "export {};\n")
    write_repo_file(repo_root, ".gitignore", "node_modules/\nstatic/\nsystem/vendor/mngr-assets/\n")
    commit_everything(repo_root, "workspace")


def _install(repo_root: Path, version: str) -> None:
    """What a finished ``npm ci`` of ``version``'s lockfile leaves: the hidden lockfile, a package, the
    workspace link, and a test run's cache."""
    npm_root = repo_root / "system"
    write_repo_file(npm_root, "node_modules/.package-lock.json", _lockfile(version))
    write_repo_file(npm_root, "node_modules/left-pad/index.js", "module.exports = 1;\n")
    (npm_root / "node_modules/notes-frontend").symlink_to("../apps/notes/frontend")
    write_repo_file(npm_root, "apps/notes/frontend/node_modules/.vite/vitest/results.json", "{}")
    write_repo_file(npm_root, "apps/notes/frontend/node_modules/.bin/marker", "")


def _stamp_bundle(repo_root: Path) -> None:
    """What the build's postbuild writes: the git trees the bundle was built from."""
    frontend = repo_root / "system/apps/notes/frontend"
    trees = subprocess.run(
        ["git", "rev-parse", "HEAD:./", "HEAD:../../../package-lock.json"],
        cwd=frontend,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    write_repo_file(repo_root / "system", _STAMP, trees)


def _fetch_mngr_assets(repo_root: Path) -> None:
    write_repo_file(repo_root, _MNGR_ASSETS_MARKER, "abc123 def456\n")


def _installed_checkout(tmp_path: Path) -> Path:
    """A checkout of the workspace holding a finished install of its lockfile."""
    checkout = tmp_path / "workspace"
    _write_workspace(checkout, "1.0.0")
    _install(checkout, "1.0.0")
    return checkout


def _built_checkout(tmp_path: Path) -> Path:
    """An installed checkout whose bundle was built and stamped after the mngr assets were fetched."""
    checkout = _installed_checkout(tmp_path)
    _fetch_mngr_assets(checkout)
    _stamp_bundle(checkout)
    return checkout


class _RecordingNpm:
    """Records the npm commands; ``prebuild`` fetches the mngr assets when they are missing and the build stamps
    the bundle, as the real scripts do."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, argv: Sequence[str], npm_root: Path, timeout_seconds: float) -> None:
        self.commands.append(tuple(argv))
        if tuple(argv) == ("npm", "run", "prebuild") and not (self.repo_root / _MNGR_ASSETS_MARKER).is_file():
            _fetch_mngr_assets(self.repo_root)
        if tuple(argv) == ("npm", "run", "build"):
            _stamp_bundle(self.repo_root)


def _worktree(main_checkout: Path, tmp_path: Path) -> Path:
    worktree = tmp_path / "worker"
    run_git(main_checkout, ("worktree", "add", "-q", "-b", "worker", str(worktree)))
    return worktree


def test_a_worktree_links_the_main_checkouts_install_and_builds_once(tmp_path: Path) -> None:
    # A worker's fresh worktree has no install; the checkout it was made from has one of the same
    # lockfile, so linking it costs no npm ci, and the second run (a catch-up's) does nothing at all.
    main_checkout = _installed_checkout(tmp_path)
    worktree = _worktree(main_checkout, tmp_path)
    npm = _RecordingNpm(worktree)

    first = ensure_frontends(worktree, npm)
    second = ensure_frontends(worktree, npm)

    assert first.install == InstallAction.LINKED
    assert first.linked_from == main_checkout.resolve()
    assert first.rebuilt_packages == ("system/apps/notes/frontend",)
    assert second.install == InstallAction.ALREADY_CURRENT
    assert second.rebuilt_packages == ()
    assert npm.commands == [_PREBUILD, _BUILD, _PREBUILD]
    linked = worktree / "system/node_modules/left-pad/index.js"
    assert linked.stat().st_ino == (main_checkout / "system/node_modules/left-pad/index.js").stat().st_ino
    assert (worktree / "system/node_modules/notes-frontend").readlink() == Path("../apps/notes/frontend")
    assert (worktree / "system/apps/notes/frontend/node_modules/.bin/marker").is_file()
    assert not (worktree / "system/apps/notes/frontend/node_modules/.vite").exists()


def test_an_npm_install_in_a_linked_worktree_leaves_the_main_checkouts_record_of_its_install_alone(
    tmp_path: Path,
) -> None:
    # npm rewrites its record of the install in place after every ``npm install``; were the two checkouts to
    # share it, a dependency added in the worktree would read as installed in the main checkout too.
    main_checkout = _installed_checkout(tmp_path)
    worktree = _worktree(main_checkout, tmp_path)
    assert ensure_frontends(worktree, _RecordingNpm(worktree)).install == InstallAction.LINKED

    with (worktree / "system/node_modules/.package-lock.json").open("w") as record:
        record.write(_lockfile("2.0.0"))

    assert ensure_frontends(main_checkout, _RecordingNpm(main_checkout)).install == InstallAction.ALREADY_CURRENT


def test_a_linked_install_leaves_none_of_the_worktrees_own_nested_packages(tmp_path: Path) -> None:
    # What a killed npm ci left nested under a frontend would shadow the hoisted package the link brings.
    main_checkout = _installed_checkout(tmp_path)
    shutil.rmtree(main_checkout / "system/apps/notes/frontend/node_modules")
    worktree = _worktree(main_checkout, tmp_path)
    write_repo_file(worktree, "system/apps/notes/frontend/node_modules/left-pad/index.js", "module.exports = 0;\n")

    preparation = ensure_frontends(worktree, _RecordingNpm(worktree))

    assert preparation.install == InstallAction.LINKED
    assert not (worktree / "system/apps/notes/frontend/node_modules").exists()
    assert (worktree / "system/node_modules/left-pad/index.js").is_file()


@pytest.mark.parametrize(
    "lockfile",
    [_lockfile("2.0.0"), json.dumps({"packages": {"": {"workspaces": ["apps/*/frontend"]}}})],
    ids=["moved", "dropped"],
)
def test_a_worktree_whose_lockfile_moved_installs_its_own(tmp_path: Path, lockfile: str) -> None:
    # A dropped package too: npm ci removes it, while a link of the main checkout's install would keep it for code
    # that still imports it.
    main_checkout = _installed_checkout(tmp_path)
    worktree = _worktree(main_checkout, tmp_path)
    write_repo_file(worktree, "system/package-lock.json", lockfile)
    commit_everything(worktree, "the update moves left-pad")
    npm = _RecordingNpm(worktree)

    preparation = ensure_frontends(worktree, npm)

    assert preparation.install == InstallAction.INSTALLED
    assert npm.commands == [("npm", "ci"), _PREBUILD, _BUILD]
    assert not (worktree / "system/node_modules").exists()


def test_an_uncommitted_frontend_change_rebuilds_a_bundle_whose_stamp_still_matches(tmp_path: Path) -> None:
    # The stamp names committed trees, so an edit not yet committed is invisible to it.
    repo_root = _built_checkout(tmp_path)
    npm = _RecordingNpm(repo_root)
    assert ensure_frontends(repo_root, npm).rebuilt_packages == ()

    write_repo_file(repo_root, "system/apps/notes/frontend/src/main.ts", "export const changed = 1;\n")
    preparation = ensure_frontends(repo_root, npm)

    assert preparation.install == InstallAction.ALREADY_CURRENT
    assert preparation.rebuilt_packages == ("system/apps/notes/frontend",)
    assert npm.commands == [_PREBUILD, _PREBUILD, _BUILD]


def test_an_edit_reverted_after_the_build_rebuilds_the_bundle_that_holds_it(tmp_path: Path) -> None:
    # The build over the uncommitted edit stamps the committed trees, so once the edit is reverted the stamp and a
    # clean status both say current while the bundle still holds the edit.
    repo_root = _built_checkout(tmp_path)
    source = repo_root / "system/apps/notes/frontend/src/main.ts"
    committed = source.read_text()
    npm = _RecordingNpm(repo_root)
    write_repo_file(repo_root, "system/apps/notes/frontend/src/main.ts", "export const experiment = 1;\n")
    assert ensure_frontends(repo_root, npm).rebuilt_packages == ("system/apps/notes/frontend",)

    source.write_text(committed)
    stamped_at = (repo_root / "system" / _STAMP).stat().st_mtime
    os.utime(source, (stamped_at + 60, stamped_at + 60))
    preparation = ensure_frontends(repo_root, npm)

    assert preparation.rebuilt_packages == ("system/apps/notes/frontend",)
    assert npm.commands == [_PREBUILD, _BUILD, _PREBUILD, _BUILD]


def test_mngr_assets_fetched_after_the_build_rebuild_a_bundle_whose_stamp_still_matches(tmp_path: Path) -> None:
    # The bundles embed the mngr assets (the embed contract) and the stamp names only the frontend's own trees, so
    # a merge that moved only the mngr pin, which the next fetch follows, would otherwise leave a stale bundle.
    repo_root = _built_checkout(tmp_path)
    stamp = repo_root / "system" / _STAMP
    os.utime(stamp, (stamp.stat().st_atime, stamp.stat().st_mtime - 60))
    npm = _RecordingNpm(repo_root)

    preparation = ensure_frontends(repo_root, npm)

    assert preparation.rebuilt_packages == ("system/apps/notes/frontend",)
    assert npm.commands == [_PREBUILD, _BUILD]


def test_a_merged_change_to_a_library_the_stamp_leaves_out_rebuilds_the_bundle(tmp_path: Path) -> None:
    # The chat builds from the dictation library, which its postbuild does not stamp, so a merge that changes only
    # that library leaves the stamp matching the tree.
    repo_root = tmp_path / "workspace"
    _write_workspace(repo_root, "1.0.0")
    write_repo_file(repo_root, "system/package.json", json.dumps({"workspaces": ["libs/*", "apps/*/frontend"]}))
    write_repo_file(repo_root, "system/libs/voice/package.json", json.dumps({"name": "voice"}))
    write_repo_file(repo_root, "system/libs/voice/src/index.ts", "export {};\n")
    write_repo_file(
        repo_root,
        "system/apps/notes/frontend/package.json",
        json.dumps(
            {
                "name": "notes-frontend",
                "dependencies": {"voice": "0.1.0"},
                "scripts": {"build": "vite build", "postbuild": _POSTBUILD},
            }
        ),
    )
    commit_everything(repo_root, "notes builds from the voice library")
    _install(repo_root, "1.0.0")
    _fetch_mngr_assets(repo_root)
    _stamp_bundle(repo_root)
    npm = _RecordingNpm(repo_root)
    assert ensure_frontends(repo_root, npm).rebuilt_packages == ()

    changed = write_repo_file(repo_root, "system/libs/voice/src/index.ts", "export const changed = 1;\n")
    commit_everything(repo_root, "the update changes the voice library")
    stamped_at = (repo_root / "system" / _STAMP).stat().st_mtime
    os.utime(changed, (stamped_at + 60, stamped_at + 60))
    preparation = ensure_frontends(repo_root, npm)

    assert preparation.rebuilt_packages == ("system/apps/notes/frontend",)
    assert npm.commands == [_PREBUILD, _PREBUILD, _BUILD]


def test_a_failing_npm_command_is_an_error(tmp_path: Path) -> None:
    repo_root = tmp_path / "workspace"
    _write_workspace(repo_root, "1.0.0")

    def failing_npm(argv: Sequence[str], npm_root: Path, timeout_seconds: float) -> None:
        raise FrontendPreparationError(f"{' '.join(argv)} failed in {npm_root} (exit 1)")

    with pytest.raises(FrontendPreparationError, match="npm ci failed"):
        ensure_frontends(repo_root, failing_npm)
