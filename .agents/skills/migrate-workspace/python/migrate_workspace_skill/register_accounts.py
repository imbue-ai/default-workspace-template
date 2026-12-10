"""Index the account folders a migration brought over, so the chat app lists them and keeps them.

Run after the accounts step of the migration's data transfer, with a copy of the old
workspace's own ``index.json``:

    uv run --no-sync .agents/skills/migrate-workspace/python/migrate_workspace_skill/register_accounts.py \\
        --source-index data/.tasks/migrate-workspace/source-accounts-index.json

Prints what it did as JSON. Its own script rather than a ``migrate_workspace.py``
subcommand: it works through the chat app's account store (``account_registration``),
whose import every other subcommand would otherwise pay for.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument(
        "--source-index",
        required=True,
        help="A copy of the old workspace's own <home>/.minds/accounts/index.json.",
    )
    args = parser.parse_args(argv)
    from migrate_workspace_skill.account_registration import register_migrated_accounts

    registration = register_migrated_accounts(Path(args.source_index))
    print(json.dumps(registration._asdict(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
