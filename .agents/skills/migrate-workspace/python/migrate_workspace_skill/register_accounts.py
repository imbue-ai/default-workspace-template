"""Index the account folders a migration brought over, so the chat app lists them and keeps them.

Run after the accounts step of the migration's data transfer, with a copy of the old
workspace's own ``index.json``:

    uv run --no-sync .agents/skills/migrate-workspace/python/migrate_workspace_skill/register_accounts.py \\
        --source-index data/.tasks/migrate-workspace/source-accounts-index.json

Prints what it did as JSON. Its own script rather than a ``migrate_workspace.py``
subcommand: it works through the chat app's account store, whose import every other
subcommand would otherwise pay for.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

from imbue.chat import accounts
from imbue.chat.harnesses.registry import build_account_binding


class AccountRegistration(NamedTuple):
    """What registering the old workspace's account folders here did, by account id."""

    registered: tuple[str, ...]
    already_indexed: tuple[str, ...]
    # Rows of the old workspace's index whose folder was not brought over: nothing to register.
    missing_folder: tuple[str, ...]
    # The account the old workspace started new chats on; registered like the others, never made the default here.
    source_default: str


def register_migrated_accounts(source_index_text: str, home: Path | None = None) -> AccountRegistration:
    """Give each account folder the copy brought over its row in this workspace's account index.

    The rows come from the old workspace's own ``index.json``, so each keeps its lane, provider and
    name. Without its row, the chat app lists the account nowhere, and its next start removes the
    folder as an abandoned sign-in, with the chats' session files inside it. A registered account's
    harness settings are brought up to this build's, as the chat app's start does for every account
    it lists (for claude, that it keeps the chats' session files).
    """
    source_index = accounts.AccountIndex.model_validate(json.loads(source_index_text))
    registered: list[str] = []
    already_indexed: list[str] = []
    missing_folder: list[str] = []
    indexed_ids = {account.id for account in accounts.read_index(home).accounts}
    for account in source_index.accounts:
        if account.id in indexed_ids:
            already_indexed.append(account.id)
            continue
        if not accounts.account_dir(account.id, home).is_dir():
            missing_folder.append(account.id)
            continue
        adopted = accounts.adopt_account(account, home)
        harness = accounts.harness_for(adopted)
        if harness is not None:
            build_account_binding(harness).ensure_account_settings(accounts.account_dir(adopted.id, home))
        registered.append(adopted.id)
    return AccountRegistration(
        registered=tuple(registered),
        already_indexed=tuple(already_indexed),
        missing_folder=tuple(missing_folder),
        source_default=source_index.default_account or source_index.mru or "",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source-index", required=True, help="A copy of the old workspace's own <home>/.minds/accounts/index.json."
    )
    args = parser.parse_args(argv)
    registration = register_migrated_accounts(Path(args.source_index).read_text(encoding="utf-8"))
    print(json.dumps(registration._asdict(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
