import json
from pathlib import Path

import pytest

from app_manifest.npm_workspace import INSTALLED_LOCKFILE
from app_manifest.npm_workspace import LOCKFILE_NAME
from app_manifest.npm_workspace import is_install_current

_LEFT_PAD = {"version": "1.3.0", "resolved": "https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz"}
_FSEVENTS = {"version": "2.3.3", "resolved": "https://registry.npmjs.org/fsevents/-/fsevents-2.3.3.tgz"}


def _write_packages(path: Path, packages: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"lockfileVersion": 3, "packages": {"": {"name": "system"}, **packages}}))


@pytest.mark.parametrize(
    ("locked", "installed", "is_current"),
    [
        pytest.param({"node_modules/left-pad": _LEFT_PAD}, {"node_modules/left-pad": _LEFT_PAD}, True, id="matching"),
        pytest.param(
            {"node_modules/left-pad": _LEFT_PAD, "node_modules/fsevents": {**_FSEVENTS, "optional": True}},
            {"node_modules/left-pad": _LEFT_PAD},
            True,
            id="optional-skipped",
        ),
        pytest.param({"node_modules/left-pad": _LEFT_PAD}, {}, False, id="missing"),
        pytest.param(
            {"node_modules/left-pad": _LEFT_PAD},
            {"node_modules/left-pad": {**_LEFT_PAD, "version": "1.2.0"}},
            False,
            id="other-version",
        ),
        pytest.param(
            {}, {"node_modules/left-pad": _LEFT_PAD}, False, id="a-package-the-lockfile-dropped-is-still-installed"
        ),
    ],
)
def test_an_install_is_current_only_when_it_holds_exactly_what_the_lockfile_locks(
    tmp_path: Path, locked: dict[str, object], installed: dict[str, object], is_current: bool
) -> None:
    _write_packages(tmp_path / LOCKFILE_NAME, locked)
    _write_packages(tmp_path / INSTALLED_LOCKFILE, installed)

    assert is_install_current(tmp_path / INSTALLED_LOCKFILE, tmp_path / LOCKFILE_NAME) is is_current


def test_an_install_without_a_lockfile_to_match_is_not_current(tmp_path: Path) -> None:
    _write_packages(tmp_path / INSTALLED_LOCKFILE, {})

    assert not is_install_current(tmp_path / INSTALLED_LOCKFILE, tmp_path / LOCKFILE_NAME)
