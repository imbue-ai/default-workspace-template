"""The outer autostart check: every create template that installs the outer boot unit installs the same one.

Templates cannot share a block, so each one that runs on a VM of its own carries a copy of the installer in
``.mngr/settings.toml``. An edit to one copy alone leaves the others' VMs recovering from a reboot differently.

This is the template's rule for itself: it runs as its own step of the template's CI, never inside a workspace's
test gate. A workspace's settings are its own to edit.

Run it from the repo root::

    uv run --no-sync system/scripts/workspace_scripts/check_outer_autostart_copies.py

Exits 1 and prints a diff against the first copy when any copy differs; 0 when they match.
"""

import argparse
import difflib
import sys
import tomllib
from pathlib import Path
from typing import Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
SETTINGS_REL: Final[str] = ".mngr/settings.toml"
OUTER_COMMAND_KEY: Final[str] = "post_host_create_outer_command__extend"
# What marks an outer command as the autostart installer: other outer commands are not copies of it.
AUTOSTART_SCRIPT_PATH: Final[str] = "/usr/local/sbin/minds-outer-autostart.sh"


def main() -> int:
    argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    ).parse_args()
    settings = tomllib.loads((REPO_ROOT / SETTINGS_REL).read_text(encoding="utf-8"))
    commands_by_template = {
        name: template[OUTER_COMMAND_KEY]
        for name, template in settings.get("create_templates", {}).items()
        if any(AUTOSTART_SCRIPT_PATH in command for command in template.get(OUTER_COMMAND_KEY, ()))
    }
    if not commands_by_template:
        print(
            f"no create template in {SETTINGS_REL} installs {AUTOSTART_SCRIPT_PATH} in its {OUTER_COMMAND_KEY}",
            file=sys.stderr,
        )
        return 1
    reference_name, reference = next(iter(commands_by_template.items()))
    differing_names = [
        name for name, commands in commands_by_template.items() if commands != reference
    ]
    if not differing_names:
        return 0
    print(
        f"The {OUTER_COMMAND_KEY} of these create templates differs from the {reference_name} template's: "
        f"{', '.join(differing_names)}. Change every copy together:",
        file=sys.stderr,
    )
    reference_text = "\n".join(reference)
    for name in differing_names:
        sys.stderr.writelines(
            difflib.unified_diff(
                reference_text.splitlines(keepends=True),
                "\n".join(commands_by_template[name]).splitlines(keepends=True),
                fromfile=reference_name,
                tofile=name,
            )
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
