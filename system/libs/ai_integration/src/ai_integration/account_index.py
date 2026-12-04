"""The chat app's account index: its schema, its one reader, and where the accounts live.

Not part of the library's API; an app lists accounts with ``ai_integration.ai.list_accounts()``.
"""

import json
import os
import pwd
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import ValidationError

from ai_integration.errors import NoUsableAccountError

# Raised when the index's shape changes; a reader refuses a higher version than it knows.
# A version-1 index has no `default_account`.
INDEX_VERSION: Final = 2

INDEX_FILENAME: Final = "index.json"
ACCOUNTS_RELATIVE_PATH: Final = (".minds", "accounts")

_ACCOUNTS_ROOT_ENV_VAR: Final = "MINDS_ACCOUNTS_ROOT"


class UnreadableAccountIndexError(NoUsableAccountError):
    """The account index exists but cannot be read whole."""


class Account(FrozenModel):
    """One signed-in provider account; ``id`` is its folder's name."""

    id: str
    # The (AI provider + harness) pairing the account signs into; it never changes.
    lane: str
    # 1-based per lane, for display only, and never reused.
    seq: int
    # The provider shown to the user: the lane's, or on the API key lane the key's, e.g. Groq.
    display: str
    # The user's name for the account, or "" for the provider's own.
    name: str = ""


class AccountIndex(FrozenModel):
    """Every signed-in account, in the order they were added."""

    version: int = INDEX_VERSION
    accounts: tuple[Account, ...] = ()
    # The account a new chat uses when none is named and nothing is pinned.
    mru: str | None = None
    # The account pinned as the one a new chat launches on; None falls back to `mru`.
    default_account: str | None = None


def _overridden_root() -> Path | None:
    override = os.environ.get(_ACCOUNTS_ROOT_ENV_VAR, "").strip()
    return Path(override) if override else None


def accounts_root() -> Path:
    """Where the chat keeps the accounts: ``$MINDS_ACCOUNTS_ROOT``, else ``$HOME``'s ``.minds/accounts``."""
    return _overridden_root() or Path.home().joinpath(*ACCOUNTS_RELATIVE_PATH)


def find_accounts_root() -> Path:
    """``accounts_root()``, unless only the passwd home holds an index, as under a Google chat's relocated ``$HOME``."""
    try:
        passwd_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        passwd_home = None
    return _find_accounts_root(passwd_home)


def _find_accounts_root(passwd_home: Path | None) -> Path:
    if _overridden_root() is not None or passwd_home is None:
        return accounts_root()
    roots = [
        home.joinpath(*ACCOUNTS_RELATIVE_PATH) for home in (Path.home(), passwd_home)
    ]
    # Python 3.12's Path.is_file raises for a folder it cannot search; os.path.isfile is False.
    return next(
        (root for root in roots if os.path.isfile(root / INDEX_FILENAME)), roots[0]
    )


def read_account_index(root: Path) -> AccountIndex:
    """The account index under ``root``, empty when there is none; raises only ``UnreadableAccountIndexError``."""
    path = root / INDEX_FILENAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return AccountIndex()
    # json.loads raises RecursionError on deeply nested input.
    except (OSError, ValueError, RecursionError) as e:
        raise UnreadableAccountIndexError(
            f"account index at {path} is unreadable: {e}"
        ) from e
    if not isinstance(payload, dict):
        raise UnreadableAccountIndexError(
            f"account index at {path} is not an object: {type(payload).__name__}"
        )
    version = payload.get("version", 0)
    if not isinstance(version, int) or isinstance(version, bool):
        raise UnreadableAccountIndexError(
            f"account index at {path} has a non-numeric version: {version!r}"
        )
    if version > INDEX_VERSION:
        raise UnreadableAccountIndexError(
            f"account index at {path} is version {version}, but this build understands "
            f"{INDEX_VERSION}. Refusing to read it rather than silently dropping accounts."
        )
    try:
        return AccountIndex.model_validate(payload)
    except ValidationError as e:
        raise UnreadableAccountIndexError(
            f"account index at {path} is not readable: {e}"
        ) from e
