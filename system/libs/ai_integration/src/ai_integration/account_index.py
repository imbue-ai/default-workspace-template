"""The chat app's account index: its schema, its one reader, where the accounts live, how each is labeled, and which is the default.

Not part of the library's API; an app lists accounts with ``ai_integration.ai.list_accounts()``.
"""

import json
import os
import pwd
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import ValidationError

from ai_integration.account_types import ACCOUNT_TYPES_BY_ID, HARNESS_LABELS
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
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return AccountIndex()
    except (OSError, ValueError) as e:
        raise UnreadableAccountIndexError(
            f"account index at {path} is unreadable: {e}"
        ) from e
    return parse_account_index(text, path)


def parse_account_index(text: str, path: Path) -> AccountIndex:
    """The index ``text`` read from ``path``; raises only ``UnreadableAccountIndexError``, naming ``path``."""
    try:
        payload = json.loads(text)
    # json.loads raises RecursionError on deeply nested input.
    except (ValueError, RecursionError) as e:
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


def choose_default_account(
    index: AccountIndex,
    lanes: Collection[str] = ACCOUNT_TYPES_BY_ID,
    *,
    # False to pass over the most recently used account, as a call from code does
    is_mru_counted: bool = True,
) -> Account | None:
    """The account a launch or call that names none runs on, among the accounts on ``lanes``; None when there is none.

    The pinned default, else the most recently used account when ``is_mru_counted``, else the
    oldest. A pin on a lane outside ``lanes`` is skipped rather than refused, and so is one on a
    lane this build lacks, which ``lanes`` leaves out by default.
    """
    usable = [account for account in index.accounts if account.lane in lanes]
    if not usable:
        return None
    pinned = next((a for a in usable if a.id == index.default_account), None)
    if pinned is not None:
        return pinned
    recent = next((a for a in usable if a.id == index.mru), None)
    if is_mru_counted and recent is not None:
        return recent
    return usable[0]


def numbered_provider(provider_display: str, number: int) -> str:
    """ "Anthropic", and "Anthropic 2" for the second one.

    The number sits on the provider noun rather than after the harness parenthetical because
    every surface that shows an account renders those as two spans at different sizes. A
    number trailing the whole composed string has no span to live in, so it was simply never
    drawn -- which is how two "Anthropic (Claude Code)" rows ended up indistinguishable.
    """
    return provider_display if number <= 1 else f"{provider_display} {number}"


def account_label(provider_display: str, harness: str, number: int) -> str:
    """ "Anthropic (Claude Code)", and "Anthropic 2 (Claude Code)" for the second one."""
    return f"{numbered_provider(provider_display, number)} ({HARNESS_LABELS[harness]})"


class NumberedAccount(FrozenModel):
    """An account as every surface shows it: numbered among the accounts that read the same, with its harness."""

    account: Account
    # The harness the account's chats run on, a key of HARNESS_LABELS.
    harness: str
    # The provider noun, or the user's own name for the account when it has one.
    display: str
    # 1-based among the accounts sharing ``display`` and ``harness``, in index order.
    number: int

    @property
    def label(self) -> str:
        return account_label(self.display, self.harness, self.number)


def number_accounts(rows: Sequence[Account]) -> list[NumberedAccount]:
    """Number the accounts the way every surface shows them; an account on a lane this build lacks is left out.

    The stored ``seq`` counts per lane, but a label names a provider and a harness, and those
    do not line up: two lanes run on pi and can both mint an OpenRouter account, so lane
    numbering gives two rows reading "OpenRouter (Pi)" with nothing between them, while a lane
    that offers many providers numbers its only Groq account "Groq 2" because an OpenRouter one
    came first. A renamed account is numbered under the name the user gave it, since that is
    what the row reads.
    """
    shown: dict[tuple[str, str], int] = {}
    numbered: list[NumberedAccount] = []
    for account in rows:
        account_type = ACCOUNT_TYPES_BY_ID.get(account.lane)
        if account_type is None:
            continue
        display = account.name if account.name != "" else account.display
        key = (display, account_type.harness)
        shown[key] = shown.get(key, 0) + 1
        numbered.append(
            NumberedAccount(
                account=account,
                harness=account_type.harness,
                display=display,
                number=shown[key],
            )
        )
    return numbered
