"""A local restic repository and a counting wrapper around the real ``restic``, for the tests of everything that
lists and exports backups."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Final

from host_backup.config import RESTIC_ENV_PATH

LOCAL_REPOSITORY_PASSWORD: Final[str] = "local-repository-password-51c07e"

# Read by the wrapper: where the real restic is, and the directory holding its ``calls`` log and the count of
# restores it is still to fail.
REAL_RESTIC_ENV: Final[str] = "WORKSPACE_BACKUPS_REAL_RESTIC"
RESTIC_WRAPPER_CONTROL_DIR_ENV: Final[str] = "WORKSPACE_BACKUPS_RESTIC_CONTROL_DIR"

_RESTIC_WRAPPER_SCRIPT: Final[str] = """#!/bin/sh
control="$WORKSPACE_BACKUPS_RESTIC_CONTROL_DIR"
echo "$*" >> "$control/calls"
case " $* " in
  *" restore "*)
    remaining="$(cat "$control/restores-to-fail" 2>/dev/null || echo 0)"
    if [ "$remaining" -gt 0 ]; then
      echo "$((remaining - 1))" > "$control/restores-to-fail"
      echo "Fatal: the wrapper failed this restore" >&2
      exit 1
    fi
    ;;
esac
exec "$WORKSPACE_BACKUPS_REAL_RESTIC" "$@"
"""


def find_real_restic() -> str | None:
    """Where the real ``restic`` is; None where it is not installed."""
    return shutil.which("restic")


def local_repository_env(repository: Path) -> dict[str, str]:
    return {
        "RESTIC_REPOSITORY": str(repository),
        "RESTIC_PASSWORD": LOCAL_REPOSITORY_PASSWORD,
    }


def _run_restic(
    arguments: list[str], env_values: dict[str, str], cwd: Path | None
) -> str:
    completed = subprocess.run(
        ["restic", *arguments],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **env_values},
        cwd=cwd,
    )
    return completed.stdout


def init_local_repository(repository: Path) -> dict[str, str]:
    """Make an empty repository, and answer the variables restic reaches it with."""
    env_values = local_repository_env(repository)
    _run_restic(["init"], env_values, None)
    return env_values


def back_up_tree(
    source: Path, env_values: dict[str, str], tags: tuple[str, ...]
) -> str:
    """Back ``source`` up from inside it, as the backup service does, so the backup holds its tree at the root;
    answers the new backup's id."""
    arguments = ["backup", "--json", "--group-by", "", "."]
    for tag in tags:
        arguments.extend(["--tag", tag])
    for line in reversed(_run_restic(arguments, env_values, source).splitlines()):
        message = json.loads(line)
        if message.get("message_type") == "summary":
            return str(message["snapshot_id"])
    raise AssertionError("restic backup printed no summary")


def write_restic_env(workspace_root: Path, env_values: dict[str, str]) -> None:
    """Install ``env_values`` as the workspace's ``restic.env``."""
    path = workspace_root / RESTIC_ENV_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{key}={value}\n" for key, value in env_values.items()))


def install_restic_wrapper(bin_directory: Path, control_directory: Path) -> None:
    """Write a ``restic`` into ``bin_directory`` that logs each run and then runs the real one."""
    bin_directory.mkdir(parents=True, exist_ok=True)
    control_directory.mkdir(parents=True, exist_ok=True)
    script = bin_directory / "restic"
    script.write_text(_RESTIC_WRAPPER_SCRIPT)
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def restic_wrapper_calls(control_directory: Path) -> list[str]:
    """The arguments of each run of the wrapper so far."""
    try:
        return (control_directory / "calls").read_text().splitlines()
    except FileNotFoundError:
        return []


def fail_next_restores(control_directory: Path, count: int) -> None:
    """Have the wrapper fail its next ``count`` restores before it runs the real restic again."""
    (control_directory / "restores-to-fail").write_text(f"{count}\n")
