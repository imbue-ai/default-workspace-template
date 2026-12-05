"""Tests for install_grok.sh, run against a stub `curl` and `uname` so none reaches the network."""

import gzip
import hashlib
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from bootstrap.testing import make_stub_bin

_SCRIPT = Path(__file__).with_name("install_grok.sh")
(_PINNED_VERSION,) = re.findall(
    r'^GROK_VERSION="([^"]+)"$', _SCRIPT.read_text(), re.MULTILINE
)
_PINNED_SHA256_LINE = re.compile(r'^(\s*sha256=")[0-9a-f]{64}"$', re.MULTILINE)


def _write_executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


def _fake_grok_script(version: str, call_log: Path) -> str:
    """A grok that prints its version line and logs each other call with its runtime dir and HOME."""
    return (
        "#!/bin/sh\n"
        'if [ "$1" = --version ]; then\n'
        f'    echo "grok {version} (0000000, public 1.0.100) [unified]"\n'
        "    exit 0\n"
        "fi\n"
        f'echo "$* runtime=$GROK_AGENT_HOST_RUNTIME_DIR home=$HOME" >> "{call_log}"\n'
    )


def _script_pinned_to(tmp_path: Path, binary_text: str) -> Path:
    """A copy of the installer whose pinned sha256s are those of ``binary_text``."""
    digest = hashlib.sha256(binary_text.encode()).hexdigest()
    text, count = _PINNED_SHA256_LINE.subn(rf'\g<1>{digest}"', _SCRIPT.read_text())
    assert count == 2
    copy = tmp_path / _SCRIPT.name
    copy.write_text(text)
    return copy


def _serve(tmp_path: Path, binary_text: str) -> Path:
    served = tmp_path / "served.gz"
    served.write_bytes(gzip.compress(binary_text.encode()))
    return served


def _run(
    tmp_path: Path,
    install_path: Path,
    *,
    arch: str,
    served: Path | None,
    script: Path = _SCRIPT,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the installer against stub `curl` and `uname`; returns the result and the curl log."""
    stub_bin = tmp_path / "stub-bin"
    curl_log = make_stub_bin(stub_bin, served_tarball=served, arch=arch)
    result = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": f"{stub_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(tmp_path / "caller-home"),
            "GROK_INSTALL_PATH": str(install_path),
            "GROK_AGENT_HOST_RUNTIME_DIR": str(tmp_path / "runtime"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, curl_log


def _logged_calls(call_log: Path) -> list[str]:
    return [line.split(" runtime=")[0] for line in call_log.read_text().splitlines()]


def test_a_grok_at_the_pinned_version_is_kept_without_a_download_and_its_runtime_baked(
    tmp_path: Path,
) -> None:
    call_log = tmp_path / "grok_calls.log"
    fake_grok = _fake_grok_script(_PINNED_VERSION, call_log)
    install_path = _write_executable(tmp_path / "bin" / "grok", fake_grok)

    result, curl_log = _run(tmp_path, install_path, arch="x86_64", served=None)

    assert result.returncode == 0, result.stderr
    assert not curl_log.exists()
    assert install_path.read_text() == fake_grok
    assert _logged_calls(call_log) == ["local-admission unpack", "agent-host warm"]


def test_the_runtime_is_baked_into_the_runtime_dir_with_a_throwaway_home_and_left_read_only(
    tmp_path: Path,
) -> None:
    call_log = tmp_path / "grok_calls.log"
    install_path = _write_executable(
        tmp_path / "bin" / "grok", _fake_grok_script(_PINNED_VERSION, call_log)
    )

    result, _ = _run(tmp_path, install_path, arch="x86_64", served=None)

    assert result.returncode == 0, result.stderr
    runtime_dir = tmp_path / "runtime"
    for line in call_log.read_text().splitlines():
        runtime, home = re.fullmatch(r".* runtime=(\S*) home=(\S*)", line).groups()
        assert runtime == str(runtime_dir)
        assert home != str(tmp_path / "caller-home")
        assert not Path(home).exists()
    assert runtime_dir.stat().st_mode & 0o222 == 0


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_a_download_that_does_not_unpack_to_the_pinned_sha256_is_refused(
    tmp_path: Path, arch: str
) -> None:
    call_log = tmp_path / "grok_calls.log"
    old_grok = _fake_grok_script("0.0.1", call_log)
    install_path = _write_executable(tmp_path / "bin" / "grok", old_grok)
    served = _serve(tmp_path, _fake_grok_script(_PINNED_VERSION, call_log))

    result, curl_log = _run(tmp_path, install_path, arch=arch, served=served)

    assert result.returncode != 0
    assert "does not unpack to its pinned sha256" in result.stderr
    assert (
        f"https://x.ai/cli/unified/agent-host-{_PINNED_VERSION}-linux-{arch}.gz"
        in curl_log.read_text()
    )
    assert install_path.read_text() == old_grok
    assert [path.name for path in install_path.parent.iterdir()] == ["grok"]
    assert not call_log.exists()


@pytest.mark.parametrize(
    ("served_version", "expected_returncode", "expected_version"),
    [(_PINNED_VERSION, 0, _PINNED_VERSION), ("0.0.2", 1, "0.0.1")],
)
def test_a_verified_download_replaces_grok_only_when_it_reports_the_pinned_version(
    tmp_path: Path, served_version: str, expected_returncode: int, expected_version: str
) -> None:
    call_log = tmp_path / "grok_calls.log"
    install_path = _write_executable(
        tmp_path / "bin" / "grok", _fake_grok_script("0.0.1", call_log)
    )
    served_binary = _fake_grok_script(served_version, call_log)

    result, _ = _run(
        tmp_path,
        install_path,
        arch="aarch64",
        served=_serve(tmp_path, served_binary),
        script=_script_pinned_to(tmp_path, served_binary),
    )

    assert result.returncode == expected_returncode, result.stderr
    assert install_path.read_text() == _fake_grok_script(expected_version, call_log)
    assert [path.name for path in install_path.parent.iterdir()] == ["grok"]
    assert call_log.exists() == (expected_returncode == 0)


def test_the_image_and_every_mngr_host_point_grok_at_the_runtime_the_installer_bakes() -> (
    None
):
    repo_root = Path(__file__).parents[2]
    (installer_dir,) = re.findall(
        r'^: "\$\{GROK_AGENT_HOST_RUNTIME_DIR:=([^}]+)\}"$',
        _SCRIPT.read_text(),
        re.MULTILINE,
    )
    dockerfile_dirs = re.findall(
        r"^ENV GROK_AGENT_HOST_RUNTIME_DIR=(\S+)$",
        (repo_root / "system" / "Dockerfile").read_text(),
        re.MULTILINE,
    )
    host_env = tomllib.loads((repo_root / ".mngr" / "settings.toml").read_text())[
        "commands"
    ]["create"]["host_env__extend"]

    assert dockerfile_dirs == [installer_dir]
    assert f"GROK_AGENT_HOST_RUNTIME_DIR={installer_dir}" in host_env
