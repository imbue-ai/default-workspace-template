"""Helpers the package's tests share."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def put_executable_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, script: str
) -> None:
    """Put an executable ``name`` running ``script`` first on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    executable = bin_dir / name
    executable.write_text(script)
    executable.chmod(0o755)
    if not os.environ["PATH"].startswith(f"{bin_dir}{os.pathsep}"):
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def put_a_local_ssh_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prelude: str = ""
) -> None:
    """Put an ``ssh`` on PATH that runs the remote command on this machine.

    rsync then makes a real transfer between two local directories through the
    same remote-shell option the script builds for the source workspace.
    ``prelude`` is Python run on each invocation before the command.
    """
    put_executable_on_path(
        tmp_path,
        monkeypatch,
        "ssh",
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        f"{prelude}"
        "args = sys.argv[1:]\n"
        "host = next(i for i, arg in enumerate(args) if arg.endswith('source-host'))\n"
        "command = [arg for arg in args[host + 1:] if arg != '--']\n"
        "os.execvp('sh', ['sh', '-c', ' '.join(command)])\n",
    )
