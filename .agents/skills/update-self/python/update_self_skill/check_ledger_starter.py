"""The ledger starter check: the template's ``docs/VERSION_HISTORY.md`` must equal ``VERSION_HISTORY_STARTER``.

A deleted ledger is recreated from that constant, and the skills that recreate it promise the result is
byte-identical to the shipped file, so an edit to one side alone breaks that promise.

This is the template's rule for itself: it runs as its own step of the template's CI, never inside a workspace's
test gate. A workspace's ledger is its own record, holding entries and notes the shipped file does not.

Run it from the repo root::

    uv run --no-sync .agents/skills/update-self/python/update_self_skill/check_ledger_starter.py

Exits 1 and prints a diff when the two differ; 0 when they match.
"""

import argparse
import difflib
import sys
from pathlib import Path
from typing import Final

from update_self_skill.update_ledger import VERSION_HISTORY_REL, VERSION_HISTORY_STARTER

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[5]


def main() -> int:
    argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    ).parse_args()
    shipped = (REPO_ROOT / VERSION_HISTORY_REL).read_text(encoding="utf-8")
    if shipped == VERSION_HISTORY_STARTER:
        return 0
    print(
        f"{VERSION_HISTORY_REL} differs from update_ledger.VERSION_HISTORY_STARTER. The template ships only "
        "the empty starter: drop any ledger entries, and change the starter text in both places together:",
        file=sys.stderr,
    )
    sys.stderr.writelines(
        difflib.unified_diff(
            shipped.splitlines(keepends=True),
            VERSION_HISTORY_STARTER.splitlines(keepends=True),
            fromfile=VERSION_HISTORY_REL,
            tofile="VERSION_HISTORY_STARTER",
        )
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
