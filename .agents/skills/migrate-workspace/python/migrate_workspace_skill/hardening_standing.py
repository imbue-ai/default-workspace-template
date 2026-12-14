"""Reading the old workspace's hardening standing, and marking what of it comes over, through the hardening library.

Kept apart from ``hardening_carry`` because the library's types are pydantic models, which the command line must not
load at import: ``carry-hardening`` imports this module inside the subcommand.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from app_manifest.hardening import (
    HardeningStatus,
    HardenOperation,
    backfill_markers,
    compute_hardening_status,
    list_hardenable_creations,
    mark_hardened,
)
from app_manifest.scope import CreationSpec, parse_creation_spec


class CarriedHardening(NamedTuple):
    """Which creations come over hardened, and why each other one does not."""

    marked: tuple[CreationSpec, ...]
    owed_on_source: tuple[str, ...]
    not_here: tuple[str, ...]


def find_carried_hardening(
    source_status: HardeningStatus, here: frozenset[CreationSpec]
) -> CarriedHardening:
    """Split the source's creations: the hardened ones this workspace has as creations of its own, which are marked,
    the ones the source still owed a pass, and the hardened ones that are not creations here."""
    hardened = {parse_creation_spec(text) for text in source_status.hardened}
    return CarriedHardening(
        marked=tuple(
            sorted(hardened & here, key=lambda spec: (spec.type.value, spec.name))
        ),
        owed_on_source=tuple(
            sorted(
                creation.creation
                for harden_pass in source_status.passes
                for creation in harden_pass.creations
            )
        ),
        not_here=tuple(
            sorted(
                f"{spec.type.value}:{spec.name}"
                for spec in hardened
                if spec not in here
            )
        ),
    )


def read_source_standing(source_clone: Path) -> HardeningStatus:
    """The hardening standing of the source's clone, once the passes it ran before markers existed are marked in it.

    Raises AppManifestError when its history or its creations cannot be read."""
    backfill_markers(source_clone, datetime.now(timezone.utc))
    return compute_hardening_status(source_clone)


def mark_carried(
    local_repo_root: Path, source_status: HardeningStatus, commit: str
) -> CarriedHardening:
    """Mark here, at ``commit``, each creation the source had hardened that is a creation of this workspace's own.

    Raises AppManifestError when a marker cannot be written."""
    carried = find_carried_hardening(
        source_status, frozenset(list_hardenable_creations(local_repo_root))
    )
    mark_hardened(
        local_repo_root,
        carried.marked,
        commit,
        HardenOperation.MIGRATE,
        datetime.now(timezone.utc),
    )
    return carried
