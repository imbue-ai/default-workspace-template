"""The modules update-self keeps its own copy of must stay byte-identical to the canonical ones.

update-self stages its skill directory from the release it updates to and runs it as a
self-contained unit, so it cannot import or run anything out of ``system/scripts/`` or a
library of a workspace that may predate it; the modules it shares are mirrored into its own
directory instead, and held byte-identical here rather than equivalent by review.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).parent / "workspace_bare_scripts"
_APP_MANIFEST_PACKAGE_DIR = Path(__file__).parents[1] / "libs" / "app_manifest" / "src" / "app_manifest"
_UPDATE_SELF_PACKAGE_DIR = (
    Path(__file__).parents[2]
    / ".agents"
    / "skills"
    / "update-self"
    / "python"
    / "update_self_skill"
)


@pytest.mark.parametrize(
    "canonical",
    [
        _SCRIPTS_DIR / "tool_env.py",
        _SCRIPTS_DIR / "run_in_background.py",
        _SCRIPTS_DIR / "venv_links.py",
        _SCRIPTS_DIR / "user_packages.py",
        _APP_MANIFEST_PACKAGE_DIR / "npm_workspace.py",
    ],
    ids=lambda path: path.name,
)
def test_update_selfs_copy_matches_the_canonical_one(canonical: Path) -> None:
    mirrored = _UPDATE_SELF_PACKAGE_DIR / canonical.name
    assert mirrored.is_file(), f"{mirrored} is missing; copy {canonical} to it"
    assert mirrored.read_bytes() == canonical.read_bytes(), (
        f"{mirrored} has drifted from {canonical}. Edit one and copy it over the other; "
        "they are two halves of one implementation, not two implementations."
    )
