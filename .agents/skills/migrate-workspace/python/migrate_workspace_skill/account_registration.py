"""Indexing the account folders a migration brought over, through the chat app's account store.

A module of its own so that ``register_accounts.py``, the entry point, imports the chat app (and
the heavy libraries under it) only when it runs, not for ``--help``.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from imbue.chat import accounts
from imbue.chat.harnesses.binding import ensure_every_account_settings


class AccountRegistration(NamedTuple):
    """What registering the old workspace's account folders here did, by account id."""

    registered: tuple[str, ...]
    already_indexed: tuple[str, ...]
    # Rows of the old workspace's index whose folder was not brought over: nothing to register.
    missing_folder: tuple[str, ...]
    # The account the old workspace started new chats on; registered like the others, never made the default here.
    source_default: str


def register_migrated_accounts(
    source_index: Path, home: Path | None = None
) -> AccountRegistration:
    """Give each account folder the copy brought over its row in this workspace's account index.

    The rows come from the old workspace's own ``index.json``, so each keeps its lane, provider and
    name. Without its row, the chat app lists the account nowhere, and its next start removes the
    folder as an abandoned sign-in, with the chats' session files inside it. Then every indexed
    account's harness settings are brought up to this build's, as the chat app's start does (for
    claude, that it keeps the chats' session files).
    """
    source = accounts.parse_index(
        source_index.read_text(encoding="utf-8"), source_index
    )
    registered: list[str] = []
    already_indexed: list[str] = []
    missing_folder: list[str] = []
    indexed_ids = {account.id for account in accounts.read_index(home).accounts}
    for account in source.accounts:
        if account.id in indexed_ids:
            already_indexed.append(account.id)
            continue
        if not accounts.account_dir(account.id, home).is_dir():
            missing_folder.append(account.id)
            continue
        registered.append(accounts.adopt_account(account, home).id)
    ensure_every_account_settings(home)
    return AccountRegistration(
        registered=tuple(registered),
        already_indexed=tuple(already_indexed),
        missing_folder=tuple(missing_folder),
        source_default=source.default_account or source.mru or "",
    )
