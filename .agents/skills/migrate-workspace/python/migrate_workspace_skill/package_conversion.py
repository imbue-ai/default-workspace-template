"""Converting the user's migrated packages to the standalone layout.

Holds the ``convert-packages`` subcommand.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from update_self_skill import user_package_migration, user_packages

# The order the kinds are converted in: a package cannot lock on a user lib that is not
# converted yet, and apps and services are what use libs.
_CONVERSION_ORDER = ("system/libs/", "system/services/", "system/apps/")


def _conversion_rank(package: str) -> int:
    return next(
        (
            rank
            for rank, parent in enumerate(_CONVERSION_ORDER)
            if package.startswith(parent)
        ),
        len(_CONVERSION_ORDER),
    )


def cmd_convert_packages(args: argparse.Namespace) -> int:
    """Convert the landed user packages with update-self's migration, the one writer of the
    standalone layout for packages that predate it; one that fails leaves the rest to go on."""
    repo_root = Path.cwd().resolve()
    is_any_failed = False
    for package in sorted(user_packages.user_packages(repo_root), key=_conversion_rank):
        is_any_failed |= (
            user_package_migration.migrate(
                repo_root, package, args.shared_lock, args.dry_run
            )
            != 0
        )
    return 1 if is_any_failed else 0
