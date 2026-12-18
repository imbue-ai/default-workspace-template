"""Tests for install_pi.sh, run against a stub `npm` that lays out a pi package the way a global install does."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="the workspace's mv and readlink are GNU's"
)

_SCRIPT = Path(__file__).with_name("install_pi.sh")
_PACKAGE = "@earendil-works/pi-coding-agent"
_CUTOFF = "2026-12-17T00:00:00Z"
_LATER_CUTOFF = "2026-12-24T00:00:00Z"
_CUTOFF_SUFFIXES = {_CUTOFF: "20261217T000000Z", _LATER_CUTOFF: "20261224T000000Z"}
_NPM_BIN_LINK = f"../lib/node_modules/{_PACKAGE}/dist/bundle/cli.js"

# Installs `<package>@<version>` under `--prefix` as a global install lays it out, logging its arguments.
_STUB_NPM = """#!/bin/sh
echo "$*" >> "$STUB_NPM_LOG"
prefix=""
spec=""
while [ $# -gt 0 ]; do
    case "$1" in
        --prefix|--before) [ "$1" = --prefix ] && prefix="$2"; shift 2 ;;
        install|-g) shift ;;
        *) spec="$1"; shift ;;
    esac
done
version="${STUB_NPM_INSTALLS_VERSION:-${spec##*@}}"
package="$prefix/lib/node_modules/@earendil-works/pi-coding-agent"
mkdir -p "$package/dist/bundle" "$prefix/bin"
printf '#!/bin/sh\\necho %s\\n' "$version" > "$package/dist/bundle/cli.js"
chmod +x "$package/dist/bundle/cli.js"
ln -sfn "../lib/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js" "$prefix/bin/pi"
"""


def _install_name(version: str, cutoff: str = _CUTOFF) -> str:
    """The directory name install_pi.sh gives `version` installed with `cutoff`."""
    return f"{version}+{_CUTOFF_SUFFIXES[cutoff]}"


class _Prefix:
    """An npm global prefix with the stub `npm` on PATH."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "prefix"
        self.root.mkdir()
        self.npm_log = tmp_path / "npm.log"
        self.npm_log.touch()
        self._stub_bin = tmp_path / "stub-bin"
        self._stub_bin.mkdir()
        npm = self._stub_bin / "npm"
        npm.write_text(_STUB_NPM)
        npm.chmod(0o755)
        self.pi_bin = self.root / "bin" / "pi"
        self.global_package = self.root / "lib" / "node_modules" / _PACKAGE
        self.versions_dir = self.root / "lib" / "pi-coding-agent"

    def install(
        self, version: str, cutoff: str = _CUTOFF, **env: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(_SCRIPT), version, cutoff],
            env={
                "PATH": f"{self._stub_bin}:/usr/bin:/bin",
                "PI_NPM_PREFIX": str(self.root),
                "STUB_NPM_LOG": str(self.npm_log),
                **env,
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def install_in_place(self, version: str, prefix: Path | None = None) -> None:
        """What `npm install -g` of pi into `prefix`, by default the global prefix itself, leaves behind."""
        subprocess.run(
            [
                str(self._stub_bin / "npm"),
                "install",
                "-g",
                "--prefix",
                str(prefix or self.root),
                f"{_PACKAGE}@{version}",
            ],
            env={"STUB_NPM_LOG": str(self.npm_log), "PATH": "/usr/bin:/bin"},
            check=True,
        )

    def pi_version(self) -> str:
        return subprocess.run(
            [str(self.pi_bin)], capture_output=True, text=True, check=True
        ).stdout.strip()

    def version_dirs(self) -> list[str]:
        return sorted(path.name for path in self.versions_dir.iterdir())

    def snapshot(self, directory: Path) -> list[tuple[str, int, float]]:
        return sorted(
            (str(path), path.lstat().st_ino, path.lstat().st_mtime)
            for path in directory.rglob("*")
        )


def test_a_first_install_puts_the_version_in_its_own_directory_behind_npms_global_tree(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)

    result = prefix.install("1.10.0")

    assert result.returncode == 0, result.stderr
    assert prefix.pi_version() == "1.10.0"
    assert prefix.pi_bin.readlink() == Path(_NPM_BIN_LINK)
    assert (
        prefix.global_package.readlink()
        == prefix.versions_dir
        / _install_name("1.10.0")
        / "lib"
        / "node_modules"
        / _PACKAGE
    )
    assert prefix.version_dirs() == [_install_name("1.10.0")]
    assert prefix.npm_log.read_text().splitlines() == [
        f"install -g --prefix {prefix.versions_dir}/.{_install_name('1.10.0')}.partial --before {_CUTOFF} {_PACKAGE}@1.10.0"
    ]


def test_the_same_version_again_changes_nothing(tmp_path: Path) -> None:
    prefix = _Prefix(tmp_path)
    assert prefix.install("1.10.0").returncode == 0
    before = prefix.snapshot(prefix.root)
    npm_calls = prefix.npm_log.read_text()

    result = prefix.install("1.10.0")

    assert result.returncode == 0, result.stderr
    assert prefix.snapshot(prefix.root) == before
    assert prefix.npm_log.read_text() == npm_calls


def test_an_in_place_install_pi_runs_from_is_left_whole_and_pi_moves_past_it(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)
    prefix.install_in_place("0.87.1")
    in_place_files = prefix.snapshot(prefix.global_package)

    result = prefix.install("1.10.0")

    assert result.returncode == 0, result.stderr
    assert prefix.pi_version() == "1.10.0"
    assert (
        prefix.pi_bin.readlink()
        == prefix.versions_dir / _install_name("1.10.0") / "bin" / "pi"
    )
    assert not prefix.global_package.is_symlink()
    assert prefix.snapshot(prefix.global_package) == in_place_files


def test_each_version_change_keeps_the_version_pi_ran_and_removes_the_rest(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)
    prefix.install_in_place("0.87.1")
    assert prefix.install("1.10.0").returncode == 0

    assert prefix.install("1.11.0").returncode == 0
    assert (
        prefix.global_package.readlink()
        == prefix.versions_dir
        / _install_name("1.11.0")
        / "lib"
        / "node_modules"
        / _PACKAGE
    )
    assert prefix.pi_bin.readlink() == Path(_NPM_BIN_LINK)
    assert prefix.version_dirs() == [_install_name("1.10.0"), _install_name("1.11.0")]

    assert prefix.install("1.12.0").returncode == 0
    assert prefix.pi_version() == "1.12.0"
    assert prefix.version_dirs() == [_install_name("1.11.0"), _install_name("1.12.0")]


def test_a_new_dependency_cutoff_installs_a_directory_of_its_own(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)
    assert prefix.install("1.10.0").returncode == 0
    first_install_files = prefix.snapshot(prefix.versions_dir / _install_name("1.10.0"))

    result = prefix.install("1.10.0", cutoff=_LATER_CUTOFF)

    assert result.returncode == 0, result.stderr
    assert prefix.pi_version() == "1.10.0"
    assert (
        prefix.global_package.readlink()
        == prefix.versions_dir
        / _install_name("1.10.0", _LATER_CUTOFF)
        / "lib"
        / "node_modules"
        / _PACKAGE
    )
    assert prefix.version_dirs() == [
        _install_name("1.10.0"),
        _install_name("1.10.0", _LATER_CUTOFF),
    ]
    assert (
        prefix.snapshot(prefix.versions_dir / _install_name("1.10.0"))
        == first_install_files
    )
    assert (
        prefix.npm_log.read_text()
        .splitlines()[-1]
        .endswith(f"--before {_LATER_CUTOFF} {_PACKAGE}@1.10.0")
    )


def test_a_directory_another_version_was_written_into_is_installed_again(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)
    assert prefix.install("1.10.0").returncode == 0
    prefix.install_in_place(
        "1.9.1", prefix=prefix.versions_dir / _install_name("1.10.0")
    )
    assert prefix.pi_version() == "1.9.1"

    result = prefix.install("1.10.0")

    assert result.returncode == 0, result.stderr
    assert prefix.pi_version() == "1.10.0"
    assert prefix.version_dirs() == [_install_name("1.10.0")]
    assert prefix.npm_log.read_text().splitlines()[-1].endswith(f"{_PACKAGE}@1.10.0")


def test_a_version_left_installed_is_switched_back_to_without_npm(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)
    prefix.install_in_place("0.87.1")
    assert prefix.install("1.10.0").returncode == 0
    prefix.install_in_place("0.87.1")
    npm_calls = prefix.npm_log.read_text()

    result = prefix.install("1.10.0")

    assert result.returncode == 0, result.stderr
    assert prefix.pi_version() == "1.10.0"
    assert prefix.npm_log.read_text() == npm_calls


def test_a_package_that_is_not_the_version_asked_for_fails_and_is_not_switched_to(
    tmp_path: Path,
) -> None:
    prefix = _Prefix(tmp_path)
    assert prefix.install("1.10.0").returncode == 0

    result = prefix.install("1.11.0", STUB_NPM_INSTALLS_VERSION="1.11.1")

    assert result.returncode != 0
    assert "npm installed pi 1.11.1, not 1.11.0" in result.stderr
    assert prefix.pi_version() == "1.10.0"
    assert not (prefix.versions_dir / _install_name("1.11.0")).exists()
