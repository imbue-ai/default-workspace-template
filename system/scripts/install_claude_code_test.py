"""Tests for install_claude_code.sh, run beside a fake _download.sh and a stub `uname` so none
reaches the network."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from bootstrap.testing import make_stub_bin

_SCRIPT = Path(__file__).with_name("install_claude_code.sh")
_RELEASES = "https://downloads.claude.ai/claude-code-releases"
_VERSION = "2.7.31415"


def _fake_claude(install_log: Path) -> str:
    return f'#!/bin/bash\necho "$@" >> "{install_log}"\n'


def _run(
    tmp_path: Path, *, arch: str, manifest_sha256: str | None = None
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    """Run the installer with a fake release served by its sibling ``download``.

    Returns the result, the URLs it downloaded, and the log of the arguments the
    downloaded binary was run with. ``manifest_sha256`` overrides the checksum the
    manifest lists, which is otherwise the served binary's.
    """
    install_log = tmp_path / "claude-install.log"
    release = tmp_path / "release"
    release.mkdir()
    binary = _fake_claude(install_log)
    (release / "claude").write_text(binary)
    platform = {"x86_64": "linux-x64", "aarch64": "linux-arm64"}[arch]
    sha256 = manifest_sha256 or hashlib.sha256(binary.encode()).hexdigest()
    (release / "manifest.json").write_text(
        json.dumps({"version": _VERSION, "platforms": {platform: {"checksum": sha256}}})
    )

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = scripts / _SCRIPT.name
    shutil.copy(_SCRIPT, script)
    download_log = tmp_path / "downloads.log"
    (scripts / "_download.sh").write_text(
        "download() {\n"
        f'    echo "$1" >> "{download_log}"\n'
        f'    cp "{release}/$(basename "$1")" "$2"\n'
        "}\n"
    )
    stub_bin = tmp_path / "stub-bin"
    make_stub_bin(stub_bin, served_tarball=None, arch=arch)

    result = subprocess.run(
        ["bash", str(script), _VERSION],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": f"{stub_bin}:/usr/bin:/bin:/usr/sbin:/sbin"},
    )
    downloads = download_log.read_text().splitlines() if download_log.exists() else []
    return result, downloads, install_log


@pytest.mark.parametrize(
    ("arch", "platform"), [("x86_64", "linux-x64"), ("aarch64", "linux-arm64")]
)
def test_only_the_pinned_release_is_downloaded_and_it_installs_itself(
    tmp_path: Path, arch: str, platform: str
) -> None:
    result, downloads, install_log = _run(tmp_path, arch=arch)

    assert result.returncode == 0, result.stderr
    assert downloads == [
        f"{_RELEASES}/{_VERSION}/manifest.json",
        f"{_RELEASES}/{_VERSION}/{platform}/claude",
    ]
    assert install_log.read_text().splitlines() == [f"install {_VERSION}"]


def test_a_binary_the_manifest_does_not_vouch_for_is_never_run(tmp_path: Path) -> None:
    result, _, install_log = _run(
        tmp_path, arch="x86_64", manifest_sha256=hashlib.sha256(b"other").hexdigest()
    )

    assert result.returncode != 0
    assert not install_log.exists()
