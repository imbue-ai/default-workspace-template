"""Test helpers: a throwaway workspace tree with user apps in it."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app_install.git import COMMITTER_EMAIL
from app_install.git import COMMITTER_NAME
from app_install.git import run_git
from app_manifest.testing import APP_ICON_MARKUP
from app_manifest.testing import write_app_manifest

MINIMAL_PYPROJECT = """\
[project]
name = "{name}"
version = "0.1.0"

[project.scripts]
{name} = "{package}.runner:main"
"""


def manifest_body(name: str, extra: str = "") -> str:
    """A user app's manifest: the scaffold's required fields, then ``extra``."""
    return f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\n{extra}'


def write_user_app(repo_root: Path, name: str, extra_manifest: str = "", is_python: bool = True) -> str:
    """Create ``system/apps/<package>`` for the app ``name`` and return the package directory's name."""
    package = name.replace("-", "_")
    write_app_manifest(repo_root, package, manifest_body(name, extra_manifest), is_icon_written=True)
    if is_python:
        (repo_root / "system" / "apps" / package / "pyproject.toml").write_text(
            MINIMAL_PYPROJECT.format(name=name, package=package)
        )
    return package


def write_app_file(repo_root: Path, package: str, relative_path: str, text: str = "") -> Path:
    """Create a file inside the app's directory."""
    path = repo_root / "system" / "apps" / package / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def write_workspace_file(repo_root: Path, relative_path: str, text: str = "") -> Path:
    """Create a file elsewhere in the workspace tree."""
    path = repo_root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def register_chat_app(repo_root: Path, url: str) -> None:
    """List the chat app at ``url`` in the workspace's app registry, where the installer looks for it."""
    write_workspace_file(repo_root, "data/.state/apps.toml", f'[[apps]]\nname = "chat"\nurl = "{url}"\n')


def never_bound(port: int) -> bool:
    """A port check for a tree nothing listens in."""
    return False


def commit_all(repository: Path, message: str) -> str:
    """Commit everything in ``repository`` and return the commit."""
    run_git(repository, ["add", "--all"])
    run_git(repository, ["commit", "--quiet", "--allow-empty", "-m", message])
    return run_git(repository, ["rev-parse", "HEAD"])


def commit_all_dated(repository: Path, message: str, date: str) -> str:
    """Commit everything in ``repository`` as if on ``date`` (an ISO 8601 time) and return the commit."""
    run_git(repository, ["add", "--all"])
    environment = {
        **os.environ,
        "GIT_AUTHOR_NAME": COMMITTER_NAME,
        "GIT_AUTHOR_EMAIL": COMMITTER_EMAIL,
        "GIT_COMMITTER_NAME": COMMITTER_NAME,
        "GIT_COMMITTER_EMAIL": COMMITTER_EMAIL,
        "GIT_AUTHOR_DATE": date,
        "GIT_COMMITTER_DATE": date,
    }
    subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "commit", "--quiet", "--allow-empty", "-m", message],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
    )
    return run_git(repository, ["rev-parse", "HEAD"])


def make_workspace_repository(directory: Path) -> Path:
    """A git repository standing in for a workspace: one commit, nothing installed."""
    directory.mkdir(parents=True, exist_ok=True)
    run_git(directory, ["init", "--quiet", "--initial-branch=main"])
    (directory / "README.md").write_text("a workspace\n")
    # The workspace's data, the installer's lock included, is never tracked.
    (directory / ".gitignore").write_text("data/\n")
    commit_all(directory, "Initial workspace commit")
    return directory


def make_published_app_repository(directory: Path, name: str, extra_manifest: str = "") -> Path:
    """A git repository holding one published app at its root, as an adopter's installer finds it."""
    directory.mkdir(parents=True, exist_ok=True)
    run_git(directory, ["init", "--quiet", "--initial-branch=main"])
    (directory / "app.toml").write_text(manifest_body(name, extra_manifest))
    (directory / "icon.svg").write_text(APP_ICON_MARKUP)
    (directory / "README.md").write_text(f"# {name}\n")
    (directory / "LICENSE").write_text("MIT License\n")
    commit_all(directory, f"{name}: first version")
    return directory


def make_bare_repository(directory: Path) -> Path:
    """An empty bare repository, standing in for one on GitHub."""
    directory.parent.mkdir(parents=True, exist_ok=True)
    run_git(directory.parent, ["init", "--quiet", "--bare", "--initial-branch=main", str(directory)])
    return directory


_STALE_CHECKOUT_GIT = """\
#!/bin/sh
"{real_git}" "$@" || exit $?
while [ "$1" = "-c" ]; do shift 2; done
case "$1" in
    clone) for argument; do checkout=$argument; done ;;
    worktree)
        [ "$2" = add ] || exit 0
        # `worktree add [<option>...] <path> <commit>`: the path is the next to last argument.
        for argument; do path=$checkout; checkout=$argument; done
        checkout=$path ;;
    *) exit 0 ;;
esac
find "$checkout" -name .git -prune -o -type f -exec touch -t 200001010000 {{}} +
"""


def leave_new_checkouts_stale(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every checkout a git command makes from now on (``git clone``, ``git worktree add``) hold an index
    whose stat data no longer matches its files, which are unchanged: a filesystem that reports other stat data
    than git recorded as it wrote the files (gVisor's, in a workspace) leaves a fresh checkout so. The git found
    first on PATH is a wrapper, written to ``directory``, that runs the real one and then moves the modification
    time of every file in the checkout."""
    real_git = shutil.which("git")
    assert real_git is not None, "git is not on PATH"
    directory.mkdir(parents=True, exist_ok=True)
    wrapper = directory / "git"
    wrapper.write_text(_STALE_CHECKOUT_GIT.format(real_git=real_git))
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")


def point_url_at(workspace: Path, url: str, repository: Path) -> None:
    """Have every git command run in ``workspace`` reach ``repository`` when it names ``url``, so no test reaches
    GitHub for a repository the installer's stand-in runtime says it created there."""
    run_git(workspace, ["config", f"url.{repository}.insteadOf", url])
