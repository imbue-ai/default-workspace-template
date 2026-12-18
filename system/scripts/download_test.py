"""Tests for _download.sh, the one way setup_system.sh downloads anything."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

from bootstrap.testing import make_stub_bin, run_sourced

_DOWNLOAD = Path(__file__).with_name("_download.sh")
_SETUP_SYSTEM = Path(__file__).with_name("setup_system.sh")

# A curl or wget invocation: the tool name followed by a flag or a URL. The apt package
# list names both tools as bare words, which this does not match.
_DIRECT_FETCH = re.compile(r"\b(?:curl|wget)\s+(?:-|https?://)")


def _download(
    url: str, dest: Path, stub_bin: Path | None = None
) -> subprocess.CompletedProcess[str]:
    return run_sourced(
        _DOWNLOAD, f'download "{url}" "{dest}"', extra_env={}, stub_bin=stub_bin
    )


def test_a_transfer_cut_off_midway_is_retried_and_the_download_completes(
    flaky_artifact_server: Any, tmp_path: Path
) -> None:
    flaky_artifact_server.cut_offs_left = 1
    dest = tmp_path / "artifact"

    result = _download(flaky_artifact_server.url, dest)

    assert result.returncode == 0, result.stderr
    assert dest.read_bytes() == flaky_artifact_server.body
    assert flaky_artifact_server.request_count == 2


def test_a_failed_download_names_its_url_and_exits_with_curls_status(
    tmp_path: Path,
) -> None:
    stub_bin = tmp_path / "stub-bin"
    # With no tarball to serve, the stub curl exits 22 on every call.
    make_stub_bin(stub_bin, served_tarball=None, arch="x86_64")
    url = f"https://example.invalid/{uuid4().hex}/artifact"

    result = _download(url, tmp_path / "artifact", stub_bin=stub_bin)

    assert result.returncode == 22
    assert url in result.stderr


def test_setup_system_fetches_nothing_except_through_the_download_helper() -> None:
    code_lines = [
        line
        for line in _SETUP_SYSTEM.read_text().splitlines()
        if not line.lstrip().startswith("#")
    ]
    assert [line for line in code_lines if _DIRECT_FETCH.search(line)] == []
