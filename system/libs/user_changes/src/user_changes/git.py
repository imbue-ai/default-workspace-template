"""Running git in the workspace repository."""

import subprocess
from collections.abc import Sequence
from pathlib import Path

from user_changes.errors import GitCommandError


def run_git(
    repo: Path, args: Sequence[str], stdin: str | None = None, is_check: bool = True
) -> str:
    """Run ``git <args>`` in ``repo`` and answer its stdout; raises GitCommandError on a non-zero exit."""
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    if is_check and completed.returncode != 0:
        raise GitCommandError(
            f"git {' '.join(args)} failed ({completed.returncode}): {completed.stderr.strip()}"
        )
    return completed.stdout


def run_git_status(
    repo: Path, args: Sequence[str], stdin: str | None = None
) -> tuple[int, str, str]:
    """Run ``git <args>`` and answer its exit code, stdout and stderr, whatever the exit."""
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode, completed.stdout, completed.stderr


def run_git_bytes(repo: Path, args: Sequence[str], stdin: bytes) -> bytes:
    """Run ``git <args>`` with binary input and output; raises GitCommandError on a non-zero exit."""
    completed = subprocess.run(
        ["git", *args], cwd=repo, input=stdin, capture_output=True, check=False
    )
    if completed.returncode != 0:
        raise GitCommandError(f"git {' '.join(args)} failed ({completed.returncode})")
    return completed.stdout


def repo_root_of(start: Path) -> Path:
    """The top of the checkout ``start`` is in."""
    return Path(run_git(start, ["rev-parse", "--show-toplevel"]).strip())


def resolve_commit(repo: Path, revision: str) -> str:
    """The full id of the commit ``revision`` names."""
    return run_git(repo, ["rev-parse", "--verify", f"{revision}^{{commit}}"]).strip()
