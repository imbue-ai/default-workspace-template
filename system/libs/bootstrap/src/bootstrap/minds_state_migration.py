"""Move the account store left under a legacy /root home into the current home tree.

The chat keeps each signed-in AI account in a folder under ``~/.minds/accounts``.
A Lima or Modal workspace whose services ran with HOME=/root therefore holds
its accounts (sign-ins, per-account settings, chat transcripts) under
``/root/.minds``. Once such a workspace's services run with HOME=/home/user,
the chat looks under ``/home/user/.minds``, finds no account, and the
workspace looks signed out with no chat history. Nothing is deleted, but
nothing is found either.

The migration runs on every bootstrap (see ``manager.main``), before any
service starts. It fires only when the resolved home is not the legacy one,
the legacy store holds at least one account, and the current home's store
holds none -- so a lived-in store is never replaced, and a fresh workspace is
untouched.

The legacy path stays behind as a symlink to the moved store. Each existing
chat is bound to its account folder by absolute path -- an agent env line for
some harnesses (``CLAUDE_CONFIG_DIR``), a credential link for others -- and an
account's plugin registry names its install paths the same way. Those paths
live in each workspace's own state, once per chat and per harness, so the
symlink keeps them all valid where a rewrite would have to find every one. It
also keeps a process that still runs with the legacy home on the same store
as the rest of the workspace.

# CLEANUP: remove this module (and its call in manager.main) once every
# workspace created with HOME=/root services has booted at least once, with
# HOME=/home/user, on a release that contains it -- after that, /root/.minds
# can never hold an unmigrated account.
"""

import os
import shutil
from pathlib import Path
from typing import Final

from loguru import logger

MINDS_STATE_DIRNAME: Final[str] = ".minds"
ACCOUNTS_DIRNAME: Final[str] = "accounts"

# Set when the chat keeps its accounts somewhere other than under the home; the
# chat ignores a blank value, and so does the migration.
ACCOUNTS_ROOT_ENV_VAR: Final[str] = "MINDS_ACCOUNTS_ROOT"

# The copy in progress. It becomes the store by one rename, so a boot that
# dies mid-copy leaves no half-filled store for the next boot to mistake for a
# lived-in one.
STAGING_DIRNAME: Final[str] = ".minds.migrating"
# Where the current home's own, account-less store is kept when the legacy one
# replaces it.
REPLACED_STATE_DIRNAME: Final[str] = ".minds.pre-migration"
# The legacy store between being replaced by the symlink and being deleted.
MIGRATED_LEGACY_DIRNAME: Final[str] = ".minds.migrated"


def _has_accounts(minds_state_dir: Path) -> bool:
    """Whether the store holds at least one account folder."""
    accounts_dir = minds_state_dir / ACCOUNTS_DIRNAME
    if not accounts_dir.is_dir():
        return False
    return any(entry.is_dir() for entry in accounts_dir.iterdir())


def _finish_interrupted_migration(
    legacy_state_dir: Path, migrated_legacy_dir: Path, current_state_dir: Path
) -> None:
    """Complete a run that died after moving the legacy store aside.

    The legacy store is moved aside only once its copy is in place at the
    current home, so the symlink can always be made and the aside copy deleted.
    """
    if not migrated_legacy_dir.exists():
        return
    if not legacy_state_dir.exists() and not legacy_state_dir.is_symlink():
        logger.info(
            "Finishing an interrupted account store migration: linking {} to {}",
            legacy_state_dir,
            current_state_dir,
        )
        legacy_state_dir.symlink_to(current_state_dir, target_is_directory=True)
    if legacy_state_dir.is_symlink():
        shutil.rmtree(migrated_legacy_dir)


def migrate_legacy_minds_state(legacy_home: Path, current_home: Path) -> bool:
    """Move the account store from a legacy home into the current home tree.

    Returns True when the store was moved. Idempotent: afterwards the legacy
    path is a symlink to the moved store, so re-runs no-op. Skipped entirely
    when ``MINDS_ACCOUNTS_ROOT`` is set (the store is then not home-resolved,
    so a home switch cannot have stranded it).
    """
    if os.environ.get(ACCOUNTS_ROOT_ENV_VAR, "").strip():
        return False
    if legacy_home == current_home:
        return False
    legacy_state_dir = legacy_home / MINDS_STATE_DIRNAME
    current_state_dir = current_home / MINDS_STATE_DIRNAME
    migrated_legacy_dir = legacy_home / MIGRATED_LEGACY_DIRNAME
    _finish_interrupted_migration(
        legacy_state_dir, migrated_legacy_dir, current_state_dir
    )
    if legacy_state_dir.is_symlink() or not _has_accounts(legacy_state_dir):
        return False
    if _has_accounts(current_state_dir):
        logger.warning(
            "Found legacy accounts at {} but {} already holds accounts; leaving both in place",
            legacy_state_dir,
            current_state_dir,
        )
        return False

    logger.info(
        "Migrating the legacy account store from {} into {}",
        legacy_state_dir,
        current_state_dir,
    )
    staging_dir = current_home / STAGING_DIRNAME
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    # The two homes are on different disks on Lima, so this is a copy, not a rename.
    shutil.copytree(legacy_state_dir, staging_dir, symlinks=True)
    if current_state_dir.exists():
        replaced_state_dir = current_home / REPLACED_STATE_DIRNAME
        if replaced_state_dir.exists():
            shutil.rmtree(replaced_state_dir)
        current_state_dir.rename(replaced_state_dir)
    staging_dir.rename(current_state_dir)

    if migrated_legacy_dir.exists():
        shutil.rmtree(migrated_legacy_dir)
    legacy_state_dir.rename(migrated_legacy_dir)
    legacy_state_dir.symlink_to(current_state_dir, target_is_directory=True)
    shutil.rmtree(migrated_legacy_dir)
    logger.info(
        "Migrated the legacy account store; {} now points at {}",
        legacy_state_dir,
        current_state_dir,
    )
    return True
