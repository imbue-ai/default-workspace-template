"""The account store: one folder per signed-in provider account, plus an index.

An account IS a folder. Nothing about which provider it belongs to, who signed in, or what
it is called lives on disk -- the folder name is random and carries no meaning, so a folder
can never drift out of sync with, or be mistaken for, the identity the UI shows. All of that
lives in one index file, which is the sole source of truth.

Signing in twice to the same real account is fine and expected: two folders that look
identical from outside. When a login expires the user makes a new one and deletes the old,
so there is deliberately no dedupe, no identity scraping, and no liveness probing anywhere
in this module.

The commit point is the INDEX WRITE, not the folder. A flow mints a folder, drives the CLI
into it, and only then commits a row. That ordering means an interrupted sign-in leaves a
folder with no row -- which `reconcile` removes at boot -- rather than a row
pointing at a half-authenticated folder the UI would offer as usable.

Concurrency: the operations that mutate the index are served concurrently by Flask. An
atomic rename prevents a *torn* file, not a *lost update*, so every
mutation takes `_index_lock` across the whole read-modify-write -- an flock, because the
server is not the only process that writes here.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import threading
import uuid
from collections.abc import Generator
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final

from ai_integration import account_index
from ai_integration.account_index import ACCOUNTS_RELATIVE_PATH
from ai_integration.account_index import Account
from ai_integration.account_index import AccountIndex
from ai_integration.account_index import INDEX_FILENAME
from ai_integration.account_index import INDEX_VERSION
from ai_integration.account_index import UnreadableAccountIndexError
from ai_integration.account_index import choose_default_account
from ai_integration.account_index import number_accounts
from ai_integration.account_index import parse_account_index
from ai_integration.account_index import read_account_index
from loguru import logger as _loguru_logger
from workspace_layout.primitives import ProviderCredentialKind

from imbue.chat.create_defaults import CreateDefaults
from imbue.chat.create_defaults import create_defaults_path
from imbue.chat.create_defaults import write_create_defaults
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.lanes import LaneNotFoundError
from imbue.chat.harnesses.lanes import get_lane
from imbue.imbue_common.model_update import to_update
from imbue.mngr.utils.file_utils import atomic_write

logger = _loguru_logger

# When the account last finished a sign-in, kept in the account's folder rather than the index so
# the index's shape (and an older build's reading of it) is unchanged.
SIGNED_IN_AT_FILENAME: Final = ".signed_in_at"
# The kind of credential the account's last sign-in stored, kept beside it for the same reason; read when the
# account is removed, for the shell's activity log.
CREDENTIAL_KIND_FILENAME: Final = ".credential_kind"

_INDEX_THREAD_LOCK = threading.Lock()
_LOCK_FILENAME: Final = "index.lock"


@contextlib.contextmanager
def _index_lock(home: Path | None = None) -> Generator[None, None, None]:
    """Hold the index across the whole read-modify-write, against every writer.

    A thread lock alone is not enough: the server is not the only process that touches
    the index -- boot's `reconcile` removes every folder the index does not name. Two processes interleaving a
    read-modify-write lose an account; one racing the sweep has its brand-new folder deleted
    out from under it.
    """
    with _INDEX_THREAD_LOCK:
        root = accounts_root(home)
        root.mkdir(parents=True, exist_ok=True)
        lock_path = root / _LOCK_FILENAME
        with lock_path.open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


class AccountError(RuntimeError):
    """An account could not be created, resolved, or removed."""

    # The sentence a page shows for this refusal, beside the developer's reason; None where the case has none.
    user_facing_message: str | None = None
    # Whether the refusal is ordinary operation the sentence fully explains, so it owes the person no more help.
    is_routine: bool = False


class NoAccountsError(AccountError):
    """No provider account is signed in, so there is nothing to bind an agent to."""

    user_facing_message = "No providers are signed in yet. Sign in to start this chat."
    is_routine = True


class AccountSignedOutError(AccountError):
    """The named account is no longer signed in: its row or its folder is gone."""

    user_facing_message = "That account is signed out. Sign in to it again, or pick another one."
    is_routine = True


class AccountIndexUnreadableError(AccountError):
    """The account index could not be read, so nothing can be said about any account."""

    user_facing_message = "Imbue Studio couldn't read this workspace's accounts."


def accounts_root(home: Path | None = None) -> Path:
    """Where account folders live. Never under /tmp -- codex refuses a home there.

    `MINDS_ACCOUNTS_ROOT` overrides the location outright. That exists for tests: the
    resolvers that reach this are several calls below anything a test constructs (a chat
    create resolves an account; the Imbue endpoint mints one), so without it a test run
    writes into the developer's own store -- which is not a hypothetical, it happened.
    """
    if home is not None:
        return home.joinpath(*ACCOUNTS_RELATIVE_PATH)
    return account_index.accounts_root()


def account_dir(account_id: str, home: Path | None = None) -> Path:
    return accounts_root(home) / account_id


def read_signed_in_at(account_id: str, home: Path | None = None) -> str | None:
    """When the account last finished a sign-in (ISO 8601, UTC), or None for one never stamped."""
    try:
        return (account_dir(account_id, home) / SIGNED_IN_AT_FILENAME).read_text().strip() or None
    except FileNotFoundError:
        return None


def stamp_signed_in(account_id: str, home: Path | None = None) -> None:
    """Record that the account finished a sign-in now."""
    atomic_write(account_dir(account_id, home) / SIGNED_IN_AT_FILENAME, datetime.now(timezone.utc).isoformat())


def stamp_credential_kind(account_id: str, kind: ProviderCredentialKind, home: Path | None = None) -> None:
    """Record the kind of credential the account's sign-in just stored."""
    atomic_write(account_dir(account_id, home) / CREDENTIAL_KIND_FILENAME, kind.value)


def read_credential_kind(account_id: str, home: Path | None = None) -> ProviderCredentialKind:
    """The kind of credential the account's last sign-in stored; unknown for an id the index does not hold, an
    account signed in before the kind was recorded, and a record that cannot be read."""
    try:
        index = read_index(home)
    except AccountError as e:
        logger.warning("Could not read the account index for an account's credential kind: {}", e)
        return ProviderCredentialKind.UNKNOWN
    if not any(account.id == account_id for account in index.accounts):
        return ProviderCredentialKind.UNKNOWN
    try:
        recorded = (account_dir(account_id, home) / CREDENTIAL_KIND_FILENAME).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ProviderCredentialKind.UNKNOWN
    except OSError as e:
        logger.warning("Could not read the credential kind of account {}: {}", account_id, e)
        return ProviderCredentialKind.UNKNOWN
    try:
        return ProviderCredentialKind(recorded)
    except ValueError:
        logger.warning("Account {} records an unknown credential kind {!r}", account_id, recorded)
        return ProviderCredentialKind.UNKNOWN


def index_path(home: Path | None = None) -> Path:
    return accounts_root(home) / INDEX_FILENAME


def read_index(home: Path | None = None) -> AccountIndex:
    """Read the index, treating absence as empty and refusing a future version.

    An index that cannot be read whole raises ``AccountError``, the error boot degrades on; any
    other error would restart the chat forever with no UI from which to remove the account.
    """
    try:
        return read_account_index(accounts_root(home))
    except UnreadableAccountIndexError as e:
        raise AccountIndexUnreadableError(str(e)) from e


def parse_index(text: str, path: Path) -> AccountIndex:
    """Parse the text of the index at ``path``, refusing it as ``read_index`` refuses an index it cannot read whole."""
    try:
        return parse_account_index(text, path)
    except UnreadableAccountIndexError as e:
        raise AccountIndexUnreadableError(str(e)) from e


def _write_index(index: AccountIndex, home: Path | None = None) -> None:
    """Serialize the index through a temp file and rename it into place, then rewrite what derives from it.

    Callers must already hold `_index_lock`; the rename only buys atomicity of the file's
    contents, not of the read-modify-write around it.
    """
    path = index_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    # Written at this build's version whatever version was read, so an older build that later
    # opens the file refuses it by its version rather than by a field it does not know.
    current = index.model_copy_update(to_update(index.field_ref().version, INDEX_VERSION))
    tmp.write_text(json.dumps(current.model_dump(), indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)
    # The workspace's create defaults are derived from the index and nothing else, so every
    # write of the index -- from the server or a script -- is what keeps them current.
    write_create_defaults(create_defaults_path(), create_defaults_for(current, home))


def harness_for(account: Account) -> HarnessType | None:
    """The harness an account's lane runs on, or None if this build no longer has that lane."""
    try:
        return get_lane(account.lane).harness
    except LaneNotFoundError:
        logger.warning("Account {} names unknown lane {}", account.id, account.lane)
        return None


def create_defaults_for(index: AccountIndex, home: Path | None = None) -> CreateDefaults | None:
    """What the workspace's `mngr create` defaults should name for `index`: the default account, or nothing.

    An account whose folder is gone yields nothing rather than the next account: a binding to
    a directory that is not there fails every call without saying signed-out, and the boot
    sweep drops such a row anyway.
    """
    chosen = choose_default_account(index)
    if chosen is None:
        return None
    harness = harness_for(chosen)
    assert harness is not None, "choose_default_account only returns accounts on a lane this build has"
    folder = account_dir(chosen.id, home)
    if not folder.is_dir():
        logger.warning(
            "Account {} has no folder on disk; writing no create defaults for it",
            chosen.id,
        )
        return None
    return CreateDefaults(harness=harness, account_id=chosen.id, account_dir=folder)


def regenerate_create_defaults(home: Path | None = None) -> None:
    """Rewrite the workspace's create defaults from the index as it stands.

    For boot: a workspace updated onto this build has accounts but no file yet, and a file
    deleted by hand comes back the same way.
    """
    with _index_lock(home):
        write_create_defaults(create_defaults_path(), create_defaults_for(read_index(home), home))


def _next_seq(index: AccountIndex, lane: str) -> int:
    """One past the highest seq this lane has ever shown.

    Deliberately not `count + 1`: deleting "Anthropic 1" while "Anthropic 2" is live would
    make the next account a second "Anthropic 2".
    """
    return max((a.seq for a in index.accounts if a.lane == lane), default=0) + 1


def mint_account_dir(home: Path | None = None) -> tuple[str, Path]:
    """Create an empty folder for a sign-in that has not happened yet.

    Returns its id and path. No index row is written -- until the flow succeeds this folder
    is invisible to everything, and `reconcile` will remove it if the flow never
    finishes.
    """
    account_id = uuid.uuid4().hex
    path = account_dir(account_id, home)
    # Under the index lock, which is what `_index_lock`'s own docstring says protects this: a
    # mint that lands while `reconcile` is walking the root has its brand-new, not-yet-committed
    # folder swept as debris. Only the mkdir is inside -- the flow that fills the folder runs
    # for minutes afterwards and holding a cross-process lock across it would wedge everything
    # else that touches the index.
    with _index_lock(home):
        # 0700: the CLIs drop `.credentials.json` / `auth.json` straight in here, and mngr uses
        # the same mode for the per-agent directories one level over.
        path.mkdir(parents=True, exist_ok=False, mode=0o700)
    return account_id, path


def commit_account(
    account_id: str,
    lane: str,
    display: str,
    home: Path | None = None,
    is_default_when_none_pinned: bool = False,
) -> Account:
    """Write the index row that makes a minted folder into a real account.

    This is the commit point of a sign-in. Everything before it is provisional.
    Idempotent: committing an id that is already indexed returns the existing row.
    Every commit, a re-authentication included, stamps the folder with when it signed in.

    `is_default_when_none_pinned` pins the account as the default when the index has no pin,
    and leaves a pin that is there alone. The first run's provider page signs in with it, so
    the provider connected first stays the one chats start on whatever is connected after it;
    without it the most recently used account, which every commit moves here, would decide.
    """
    path = account_dir(account_id, home)
    if not path.is_dir():
        raise AccountError(f"cannot commit account {account_id}: {path} does not exist")
    with _index_lock(home):
        index = read_index(home)
        # Re-authenticating writes the same folder a second time. The row already exists and
        # agents hold its id by label, so the id and the seq are kept rather than renumbered;
        # only the credential on disk changed. The DISPLAY can change, though: re-keying the
        # bring-your-own-key lane may name a different provider, and leaving the old noun
        # there makes every label a lie ("OpenRouter (Pi)" for a Groq key).
        existing = next((a for a in index.accounts if a.id == account_id), None)
        # `Account.lane` is immutable, and this is where that is enforced. Keeping the
        # stored value and ignoring the argument would let a re-auth on the WRONG lane
        # commit: the row still says anthropic while codex's config sits in its folder, and
        # every chat bound there resolves a claude harness against codex credentials.
        if existing is not None and existing.lane != lane:
            raise AccountError(
                f"account {account_id} is on lane {existing.lane!r}, not {lane!r}; an account's lane never changes"
            )
        # Before the index write, so the account list that write announces to every chat page carries it.
        stamp_signed_in(account_id, home)
        default_account = (
            account_id if is_default_when_none_pinned and index.default_account is None else index.default_account
        )
        if existing is not None:
            if existing.display != display:
                existing = existing.model_copy_update(to_update(existing.field_ref().display, display))
            rows = tuple(existing if a.id == account_id else a for a in index.accounts)
            _write_index(
                index.model_copy_update(
                    to_update(index.field_ref().accounts, rows),
                    to_update(index.field_ref().mru, account_id),
                    to_update(index.field_ref().default_account, default_account),
                ),
                home,
            )
            return existing
        account = Account(id=account_id, lane=lane, seq=_next_seq(index, lane), display=display)
        _write_index(
            index.model_copy_update(
                to_update(index.field_ref().accounts, (*index.accounts, account)),
                to_update(index.field_ref().mru, account_id),
                to_update(index.field_ref().default_account, default_account),
            ),
            home,
        )
    logger.info("Committed account {} on lane {} (seq {})", account_id, lane, account.seq)
    return account


def adopt_account(account: Account, home: Path | None = None) -> Account:
    """Index an account folder brought in whole from another workspace, as that workspace's index described it.

    The folder must already be here: a migration copies it in, credential and chat history alike, and this
    is the row that makes it an account. Without the row, boot's ``reconcile`` takes the folder for an
    abandoned sign-in and removes it, chat history included. The lane, the provider noun and the name the
    user gave it are kept; the seq is renumbered for this index. Neither the default nor the most recently
    used account moves, and the folder keeps the sign-in time it arrived with. Idempotent: an id already
    indexed returns the existing row.
    """
    path = account_dir(account.id, home)
    if not path.is_dir():
        raise AccountError(f"cannot adopt account {account.id}: {path} does not exist")
    with _index_lock(home):
        index = read_index(home)
        existing = next((a for a in index.accounts if a.id == account.id), None)
        if existing is not None:
            return existing
        adopted = account.model_copy_update(to_update(account.field_ref().seq, _next_seq(index, account.lane)))
        _write_index(index.model_copy_update(to_update(index.field_ref().accounts, (*index.accounts, adopted))), home)
    logger.info("Adopted account {} on lane {} (seq {})", adopted.id, adopted.lane, adopted.seq)
    return adopted


# The one subdirectory of an account folder that is the user's, not the credential's.
# claude is bound by pointing CLAUDE_CONFIG_DIR at the account, and it writes its session
# JSONLs to `<config dir>/projects/` -- so the folder holds chat history as well as a
# credential, and removing the account wholesale would take every bound chat's transcript
# with it. Deleting a credential is reversible by signing in again; deleting a transcript
# is not.
KEPT_ON_DISCARD: Final = ("projects",)

# CLEANUP: where a re-auth used to park the credential it replaced, and the marker for a file that
# did not exist before it. `reconcile` restores and removes any left behind; remove these and
# `_restore_legacy_reauth_backup` once every workspace has booted a build without parking.
_LEGACY_REAUTH_BACKUP_DIRNAME: Final = ".minds-reauth-backup"
_LEGACY_ABSENT_SUFFIX: Final = ".absent"


def _restore_legacy_reauth_backup(account_id: str, home: Path | None) -> int:
    """Put back a credential an older build parked mid-re-auth, and remove the parking spot.

    A re-auth on that build moved the working credential aside before signing in, so one that
    died part way left the only copy here. Returns how many files it covered.
    """
    folder = account_dir(account_id, home)
    backup = folder / _LEGACY_REAUTH_BACKUP_DIRNAME
    if not backup.is_dir():
        return 0
    restored = 0
    for child in sorted(backup.iterdir()):
        if child.name.endswith(_LEGACY_ABSENT_SUFFIX):
            continue
        target = folder / child.name
        if (backup / f"{child.name}{_LEGACY_ABSENT_SUFFIX}").exists():
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(child.read_bytes())
            target.chmod(0o600)
        restored += 1
    shutil.rmtree(backup, ignore_errors=True)
    return restored


def discard_account_dir(account_id: str, home: Path | None = None) -> None:
    """Remove an account folder's credentials, keeping anything the user cannot re-create.

    Used both for a minted-but-uncommitted folder after an abandoned sign-in, and for a
    committed account the user deleted. What survives is `KEPT_ON_DISCARD`; when nothing
    survives the folder itself goes.
    """
    root = account_dir(account_id, home)
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        if child.name in KEPT_ON_DISCARD:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
    # Empty unless something was kept, in which case the husk stays and `reconcile` leaves
    # it alone.
    with contextlib.suppress(OSError):
        root.rmdir()


def delete_account(account_id: str, home: Path | None = None) -> Account:
    """Drop the row, remove the folder, and clear the mru and the default if they pointed here; answers the row
    that was dropped.

    This takes the credential off DISK. It does not reach into a process that already read it:
    a running agent holds what it loaded at startup, so a chat bound to this account could keep
    answering until it next restarts. What stops immediately is anything that reads the folder
    afresh, which includes starting a new chat on it, and the chat app's send path, which refuses
    the user's messages to a chat whose account is gone.

    Agents bound here keep their transcripts (see `KEPT_ON_DISCARD`) and nothing rebinds them:
    their `account` label becomes a dangling reference, which is the cost of delete-and-re-add
    over re-authenticating in place. They keep running rather than being stopped, so a turn in
    progress finishes and a later switch can still ask the old agent for its handoff summary.
    """
    with _index_lock(home):
        index = read_index(home)
        removed = next((a for a in index.accounts if a.id == account_id), None)
        if removed is None:
            raise AccountError(f"no such account: {account_id}")
        remaining = tuple(a for a in index.accounts if a.id != account_id)
        mru = None if index.mru == account_id else index.mru
        default_account = None if index.default_account == account_id else index.default_account
        _write_index(
            index.model_copy_update(
                to_update(index.field_ref().accounts, remaining),
                to_update(index.field_ref().mru, mru),
                to_update(index.field_ref().default_account, default_account),
            ),
            home,
        )
    discard_account_dir(account_id, home)
    logger.info("Deleted account {}", account_id)
    return removed


def rename_account(account_id: str, name: str, home: Path | None = None) -> Account:
    """Give an account a user-chosen name, or "" to go back to the provider's own.

    A rename is display only. Nothing keys off it -- not the folder, not the binding, not the
    harness -- so it cannot break a chat, and two accounts may share a name.
    """
    with _index_lock(home):
        index = read_index(home)
        renamed = None
        rows = []
        for account in index.accounts:
            if account.id != account_id:
                rows.append(account)
                continue
            renamed = account.model_copy_update(to_update(account.field_ref().name, name.strip()))
            rows.append(renamed)
        if renamed is None:
            raise AccountError(f"no such account: {account_id}")
        _write_index(index.model_copy_update(to_update(index.field_ref().accounts, tuple(rows))), home)
    return renamed


def account_label_for(account_id: str, home: Path | None = None) -> str:
    """The label the picker shows for one signed-in account. Raises ``AccountError`` when the index lacks it."""
    for numbered in number_accounts(read_index(home).accounts):
        if numbered.account.id == account_id:
            return numbered.label
    raise AccountSignedOutError(f"no such account: {account_id}")


def set_mru(account_id: str, home: Path | None = None) -> None:
    with _index_lock(home):
        index = read_index(home)
        if not any(a.id == account_id for a in index.accounts):
            raise AccountError(f"no such account: {account_id}")
        _write_index(index.model_copy_update(to_update(index.field_ref().mru, account_id)), home)


def set_default_account(account_id: str, is_default: bool, home: Path | None = None) -> None:
    """Pin `account_id` as the account a new chat launches on, or unpin it.

    Unpinning an account that is not the pinned one changes nothing: the user's pin stands
    until the user moves it, so a stale toggle from another page cannot clear it.
    """
    with _index_lock(home):
        index = read_index(home)
        if not any(a.id == account_id for a in index.accounts):
            raise AccountError(f"no such account: {account_id}")
        if is_default:
            default_account: str | None = account_id
        elif index.default_account == account_id:
            default_account = None
        else:
            return
        _write_index(index.model_copy_update(to_update(index.field_ref().default_account, default_account)), home)


def account_exists(account_id: str, home: Path | None = None) -> bool:
    """Whether the index still names this account. No folder check, deliberately.

    Used by a re-auth about to commit, to tell "the user deleted this while I was working" from
    "the folder is momentarily odd". Deletion drops the ROW; the folder may outlive it when
    something in `KEPT_ON_DISCARD` survives, so the row is the honest question.
    """
    return any(a.id == account_id for a in read_index(home).accounts)


def resolve_account(account_id: str, home: Path | None = None) -> Account:
    """Resolve an explicit id to its row, checking that its folder is still there.

    Deliberately does NOT answer "which account should a new agent use". That question needs
    to know which lanes this build actually has, which lives in `binding.resolve_binding` --
    and two functions answering it differently is how the launcher and a new project's
    starter chat ended up on different accounts.
    """
    index = read_index(home)
    if not index.accounts:
        raise NoAccountsError("no provider accounts exist yet")
    for account in index.accounts:
        if account.id == account_id:
            # A row whose folder is gone would bind an agent to a directory that is not
            # there, and the harness fails every call rather than reporting signed-out.
            # Refusing here is what turns that into something the user can act on.
            if not account_dir(account.id, home).is_dir():
                raise AccountSignedOutError(f"account {account_id} has no folder on disk; sign in to it again")
            return account
    raise AccountSignedOutError(f"no such account: {account_id}")


def reconcile(home: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Make the index and the folders agree, in BOTH directions. Called at boot.

    An account is a row plus a folder, and either one alone is broken:

    * a folder with no row is unreachable debris -- a sign-in that died between minting and
      committing. It may hold a real credential, but no row means no id anything can name it
      by, so it is removed;
    * a row with no folder is WORSE, because it looks like it works. The picker offers it,
      a chat binds to it, and the harness is pointed at a directory that is not there --
      codex reports `CODEX_HOME points to "..." but that path does not exist` and every model
      call fails, which surfaces to the user as an empty model bar rather than as a
      signed-out account. Observed in a real workspace, so the row is dropped and the user
      is asked to sign in again rather than left with a broken one that looks fine.

    Returns (folders removed, rows dropped).
    """
    root = accounts_root(home)
    if not root.is_dir():
        return ((), ())
    with _index_lock(home):
        index = read_index(home)
        known = {a.id for a in index.accounts}
        for account in index.accounts:
            restored = _restore_legacy_reauth_backup(account.id, home)
            if restored:
                logger.warning(
                    "Restored {} credential file(s) for account {} from an interrupted re-auth", restored, account.id
                )
        removed = []
        for child in sorted(root.iterdir()):
            if child.name == _LOCK_FILENAME:
                continue
            if not child.is_dir() or child.name in known:
                continue
            # A folder holding only what `discard_account_dir` keeps is not debris from a
            # half-finished sign-in -- it is a deleted account's chat history, deliberately
            # left behind. Removing it here would undo that one boot later. An EMPTY folder
            # is debris and must still go, which is why this asks for a non-empty subset.
            contents = {c.name for c in child.iterdir()}
            if contents and contents <= set(KEPT_ON_DISCARD):
                continue
            shutil.rmtree(child, ignore_errors=True)
            removed.append(child.name)

        kept = tuple(a for a in index.accounts if account_dir(a.id, home).is_dir())
        dropped = tuple(a.id for a in index.accounts if a not in kept)
        if dropped:
            kept_ids = {a.id for a in kept}
            mru = index.mru if index.mru in kept_ids else None
            default_account = index.default_account if index.default_account in kept_ids else None
            _write_index(
                index.model_copy_update(
                    to_update(index.field_ref().accounts, kept),
                    to_update(index.field_ref().mru, mru),
                    to_update(index.field_ref().default_account, default_account),
                ),
                home,
            )
    if removed:
        logger.info("Removed {} unreachable account folder(s): {}", len(removed), ", ".join(removed))
    if dropped:
        logger.warning(
            "Dropped {} account row(s) whose folder is gone; they must be signed in again: {}",
            len(dropped),
            ", ".join(dropped),
        )
    return tuple(removed), dropped
