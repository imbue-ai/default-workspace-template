"""Tests for the account store.

Every test passes an explicit `home` so nothing touches the real `~/.minds`.
"""

import json
import shutil
import tomllib
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest
from ai_integration.account_index import UnreadableAccountIndexError
from ai_integration.testing import UNREADABLE_INDEX_CONTENTS
from workspace_layout.primitives import ProviderCredentialKind

from imbue.chat.accounts import Account
from imbue.chat.accounts import AccountError
from imbue.chat.accounts import CREDENTIAL_KIND_FILENAME
from imbue.chat.accounts import INDEX_VERSION
from imbue.chat.accounts import SIGNED_IN_AT_FILENAME
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import accounts_root
from imbue.chat.accounts import adopt_account
from imbue.chat.accounts import choose_default_account
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import delete_account
from imbue.chat.accounts import discard_account_dir
from imbue.chat.accounts import index_path
from imbue.chat.accounts import mint_account_dir
from imbue.chat.accounts import read_credential_kind
from imbue.chat.accounts import read_index
from imbue.chat.accounts import read_signed_in_at
from imbue.chat.accounts import reconcile
from imbue.chat.accounts import regenerate_create_defaults
from imbue.chat.accounts import rename_account
from imbue.chat.accounts import resolve_account
from imbue.chat.accounts import set_default_account
from imbue.chat.accounts import set_mru
from imbue.chat.accounts import stamp_credential_kind
from imbue.chat.create_defaults import create_defaults_path
from imbue.chat.testing import read_create_defaults_type
from imbue.imbue_common.model_update import to_update


def _add(home: Path, lane: str, display: str) -> Account:
    account_id, _ = mint_account_dir(home)
    return commit_account(account_id, lane, display, home)


def test_an_empty_store_reads_as_empty(tmp_path: Path) -> None:
    index = read_index(tmp_path)
    assert index.accounts == ()
    assert index.mru is None
    assert index.version == INDEX_VERSION


def test_mint_then_commit_round_trips(tmp_path: Path) -> None:
    account_id, path = mint_account_dir(tmp_path)
    assert path.is_dir()
    # Minting alone commits nothing -- the index write is the commit point.
    assert read_index(tmp_path).accounts == ()

    account = commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    assert account.id == account_id
    assert account.seq == 1
    assert read_index(tmp_path).accounts == (account,)


def test_the_folder_name_carries_no_identity(tmp_path: Path) -> None:
    """The whole point of a random id: nothing on disk claims a lane or a number."""
    first = _add(tmp_path, "opencode-go", "Opencode Go")
    second = _add(tmp_path, "opencode-go", "Opencode Go")
    assert "opencode" not in first.id
    # Same lane, adjacent seq, unrelated ids -- nothing about the folder is derived.
    assert first.id != second.id
    assert not second.id.startswith(first.id[:8])
    assert account_dir(first.id, tmp_path).name == first.id


def test_seq_counts_per_lane(tmp_path: Path) -> None:
    assert _add(tmp_path, "anthropic", "Anthropic").seq == 1
    assert _add(tmp_path, "anthropic", "Anthropic").seq == 2
    # A different lane numbers independently.
    assert _add(tmp_path, "google", "Gemini").seq == 1


def test_seq_is_never_reused_after_a_delete(tmp_path: Path) -> None:
    """`count + 1` would mint a duplicate of a live account's number."""
    first = _add(tmp_path, "anthropic", "Anthropic")
    second = _add(tmp_path, "anthropic", "Anthropic")
    assert second.seq == 2

    delete_account(first.id, tmp_path)
    assert _add(tmp_path, "anthropic", "Anthropic").seq == 3


def test_committing_sets_the_mru(tmp_path: Path) -> None:
    _add(tmp_path, "anthropic", "Anthropic")
    second = _add(tmp_path, "google", "Gemini")
    assert read_index(tmp_path).mru == second.id


def test_delete_removes_the_row_the_folder_and_a_stale_mru(tmp_path: Path) -> None:
    account = _add(tmp_path, "anthropic", "Anthropic")
    assert account_dir(account.id, tmp_path).is_dir()

    removed = delete_account(account.id, tmp_path)

    assert removed == account
    index = read_index(tmp_path)
    assert index.accounts == ()
    assert index.mru is None
    assert not account_dir(account.id, tmp_path).exists()


def test_delete_leaves_an_unrelated_mru_alone(tmp_path: Path) -> None:
    keeper = _add(tmp_path, "anthropic", "Anthropic")
    doomed = _add(tmp_path, "google", "Gemini")
    set_mru(keeper.id, tmp_path)

    delete_account(doomed.id, tmp_path)
    assert read_index(tmp_path).mru == keeper.id


def test_deleting_an_unknown_account_raises(tmp_path: Path) -> None:
    with pytest.raises(AccountError):
        delete_account("nope", tmp_path)


def test_resolve_answers_an_explicit_id_only(tmp_path: Path) -> None:
    """ "Which account should a new agent use" is `binding.resolve_binding`'s question, not
    this one -- it needs to know which lanes the build has, and two functions answering it
    differently would land two launches on different providers."""
    first = _add(tmp_path, "anthropic", "Anthropic")
    second = _add(tmp_path, "google", "Gemini")

    assert resolve_account(first.id, tmp_path) == first
    assert resolve_account(second.id, tmp_path) == second


def test_resolve_raises_when_nothing_exists_or_the_id_is_unknown(tmp_path: Path) -> None:
    with pytest.raises(AccountError):
        resolve_account("whatever", tmp_path)
    _add(tmp_path, "anthropic", "Anthropic")
    with pytest.raises(AccountError):
        resolve_account("nope", tmp_path)


def test_committing_the_same_folder_twice_keeps_its_id_and_position(tmp_path: Path) -> None:
    """Re-authenticating commits the same folder again.

    The id and the seq must not move -- agents hold the id by label, and renumbering would
    orphan them. The DISPLAY may: re-keying the bring-your-own-key lane can name a different
    provider, and leaving the old noun there makes every label say something untrue.
    """
    other = _add(tmp_path, "anthropic", "Anthropic")
    account_id, _ = mint_account_dir(tmp_path)
    first = commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    set_mru(other.id, tmp_path)

    second = commit_account(account_id, "anthropic", "Renamed", tmp_path)

    assert (second.id, second.seq, second.lane) == (first.id, first.seq, first.lane)
    assert second.display == "Renamed"
    index = read_index(tmp_path)
    assert [a.id for a in index.accounts] == [other.id, account_id]
    assert [a.display for a in index.accounts] == ["Anthropic", "Renamed"]
    assert index.mru == account_id


def test_every_commit_stamps_when_the_account_signed_in(tmp_path: Path) -> None:
    """A re-authentication is a commit of the same folder, and it moves the stamp forward, so a
    chat page can tell an account signed in again after a turn failed on it."""
    account_id, _ = mint_account_dir(tmp_path)
    assert read_signed_in_at(account_id, tmp_path) is None
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    (account_dir(account_id, tmp_path) / SIGNED_IN_AT_FILENAME).write_text("2000-01-01T00:00:00+00:00")

    commit_account(account_id, "anthropic", "Anthropic", tmp_path)

    stamp = read_signed_in_at(account_id, tmp_path)
    assert stamp is not None
    assert datetime.fromisoformat(stamp) > datetime(2000, 1, 1, tzinfo=timezone.utc)


def test_a_commit_refused_for_the_wrong_lane_leaves_the_sign_in_stamp_alone(tmp_path: Path) -> None:
    account_id, _ = mint_account_dir(tmp_path)
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    (account_dir(account_id, tmp_path) / SIGNED_IN_AT_FILENAME).write_text("2000-01-01T00:00:00+00:00")

    with pytest.raises(AccountError):
        commit_account(account_id, "openai", "OpenAI", tmp_path)

    assert read_signed_in_at(account_id, tmp_path) == "2000-01-01T00:00:00+00:00"


def test_committing_a_folder_that_does_not_exist_raises(tmp_path: Path) -> None:
    with pytest.raises(AccountError):
        commit_account("never-minted", "anthropic", "Anthropic", tmp_path)


def test_reconcile_removes_unreachable_folders_and_keeps_committed_ones(tmp_path: Path) -> None:
    """A folder with no row is debris; one with a row is an account."""
    kept = _add(tmp_path, "anthropic", "Anthropic")
    abandoned, abandoned_path = mint_account_dir(tmp_path)

    removed, dropped = reconcile(tmp_path)

    assert removed == (abandoned,)
    assert dropped == ()
    assert not abandoned_path.exists()
    assert account_dir(kept.id, tmp_path).is_dir()


def test_an_adopted_folder_from_another_workspace_survives_reconcile_with_its_history_and_moves_no_default(
    tmp_path: Path,
) -> None:
    """A migration copies another workspace's account folders in; unindexed, boot would remove them as debris."""
    own = _add(tmp_path, "anthropic", "Anthropic")
    set_default_account(own.id, True, tmp_path)
    brought = account_dir("7d2cec44336e4fcd88b8865bfdff5a68", tmp_path)
    (brought / "projects" / "-mngr-vol-home-workspace").mkdir(parents=True)
    (brought / "projects" / "-mngr-vol-home-workspace" / "6f8c51e1.jsonl").write_text("{}\n")
    (brought / ".credentials.json").write_text("{}")
    (brought / SIGNED_IN_AT_FILENAME).write_text("2026-09-18T17:03:00+00:00")
    as_the_old_index_had_it = Account(
        id="7d2cec44336e4fcd88b8865bfdff5a68", lane="anthropic", seq=1, display="Anthropic", name="work"
    )

    adopted = adopt_account(as_the_old_index_had_it, tmp_path)
    again = adopt_account(as_the_old_index_had_it, tmp_path)
    removed, dropped = reconcile(tmp_path)

    index = read_index(tmp_path)
    assert (adopted.seq, adopted.name, adopted.lane) == (2, "work", "anthropic")
    assert again == adopted
    assert [a.id for a in index.accounts] == [own.id, adopted.id]
    assert (index.default_account, index.mru) == (own.id, own.id)
    assert (removed, dropped) == ((), ())
    assert (brought / "projects" / "-mngr-vol-home-workspace" / "6f8c51e1.jsonl").is_file()
    assert read_signed_in_at(adopted.id, tmp_path) == "2026-09-18T17:03:00+00:00"


def test_adopting_a_folder_that_is_not_here_raises(tmp_path: Path) -> None:
    with pytest.raises(AccountError, match="does not exist"):
        adopt_account(Account(id="0" * 32, lane="anthropic", seq=1, display="Anthropic"), tmp_path)


def test_reconcile_drops_a_row_whose_folder_is_gone(tmp_path: Path) -> None:
    """The dangerous direction: a row with no folder LOOKS usable and is not.

    Seen in a real workspace -- codex reported `CODEX_HOME points to "..." but that path does
    not exist` on every call, which reaches the user as an empty model bar rather than as a
    signed-out account. Dropping the row is what turns it back into "sign in again".
    """
    survivor = _add(tmp_path, "anthropic", "Anthropic")
    broken = _add(tmp_path, "openai", "OpenAI")
    shutil.rmtree(account_dir(broken.id, tmp_path))

    removed, dropped = reconcile(tmp_path)

    assert removed == ()
    assert dropped == (broken.id,)
    assert [a.id for a in read_index(tmp_path).accounts] == [survivor.id]


def test_reconcile_clears_an_mru_pointing_at_a_dropped_row(tmp_path: Path) -> None:
    """Otherwise the next chat resolves an account that reconcile just removed."""
    broken = _add(tmp_path, "openai", "OpenAI")
    set_mru(broken.id, tmp_path)
    shutil.rmtree(account_dir(broken.id, tmp_path))

    reconcile(tmp_path)

    assert read_index(tmp_path).mru is None


def test_resolving_a_row_whose_folder_is_gone_is_refused(tmp_path: Path) -> None:
    """Binding an agent to a directory that is not there fails every call instead of once."""
    broken = _add(tmp_path, "openai", "OpenAI")
    shutil.rmtree(account_dir(broken.id, tmp_path))

    with pytest.raises(AccountError):
        resolve_account(broken.id, tmp_path)


def test_reconcile_is_a_no_op_on_a_store_that_was_never_used(tmp_path: Path) -> None:
    assert reconcile(tmp_path) == ((), ())


def test_discard_is_idempotent(tmp_path: Path) -> None:
    account_id, path = mint_account_dir(tmp_path)
    discard_account_dir(account_id, tmp_path)
    discard_account_dir(account_id, tmp_path)
    assert not path.exists()


def test_a_future_index_version_is_refused_rather_than_misread(tmp_path: Path) -> None:
    """A reverted build must not read a newer index as "no accounts" and start minting
    over the top of one."""
    _add(tmp_path, "anthropic", "Anthropic")
    path = index_path(tmp_path)
    path.write_text(path.read_text().replace(f'"version": {INDEX_VERSION}', '"version": 99'))

    with pytest.raises(AccountError, match="version 99"):
        read_index(tmp_path)


def test_an_unreadable_index_raises_rather_than_returning_empty(tmp_path: Path) -> None:
    _add(tmp_path, "anthropic", "Anthropic")
    index_path(tmp_path).write_text("{ not json")
    with pytest.raises(AccountError):
        read_index(tmp_path)


@pytest.mark.parametrize("case", list(UNREADABLE_INDEX_CONTENTS))
def test_every_index_the_reader_refuses_is_an_account_error(tmp_path: Path, case: str) -> None:
    """Boot degrades on an AccountError; any other error escapes it and supervisord restarts forever."""
    path = index_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(UNREADABLE_INDEX_CONTENTS[case])

    with pytest.raises(AccountError) as raised:
        read_index(tmp_path)

    assert str(raised.value).startswith(f"account index at {path} ")
    assert type(raised.value.__cause__) is UnreadableAccountIndexError


@pytest.mark.parametrize("case", ["newer-version", "unknown-field"])
def test_no_write_goes_through_an_index_the_reader_refuses(tmp_path: Path, case: str) -> None:
    """Every write rewrites the whole index at this build's version, so one that went through would drop what it could not read."""
    account = _add(tmp_path, "anthropic", "Anthropic")
    contents = UNREADABLE_INDEX_CONTENTS[case]
    index_path(tmp_path).write_bytes(contents)
    create_defaults = create_defaults_path().read_bytes()
    writes = (
        lambda: commit_account(account.id, "anthropic", "Anthropic", tmp_path),
        lambda: rename_account(account.id, "Work", tmp_path),
        lambda: set_mru(account.id, tmp_path),
        lambda: set_default_account(account.id, True, tmp_path),
        lambda: delete_account(account.id, tmp_path),
    )

    for write in writes:
        with pytest.raises(AccountError):
            write()

    assert index_path(tmp_path).read_bytes() == contents
    assert create_defaults_path().read_bytes() == create_defaults
    assert account_dir(account.id, tmp_path).is_dir()


def test_an_accounts_folder_that_is_a_file_is_an_account_error(tmp_path: Path) -> None:
    """Nothing can be written there either, so it is reported rather than read as no accounts."""
    root = accounts_root(tmp_path)
    root.parent.mkdir(parents=True)
    root.write_text("")

    with pytest.raises(AccountError, match="unreadable"):
        read_index(tmp_path)


def test_discarding_an_account_keeps_its_chat_history(tmp_path: Path) -> None:
    """claude is bound by pointing CLAUDE_CONFIG_DIR at the account, and it writes its
    session transcripts inside. Removing the folder wholesale did not just stop the bound
    chats working -- it made them render empty, permanently."""
    account_id, path = mint_account_dir(tmp_path)
    (path / ".credentials.json").write_text("{}")
    session = path / "projects" / "-home-user-workspace"
    session.mkdir(parents=True)
    (session / "abc.jsonl").write_text('{"type":"user"}\n')

    discard_account_dir(account_id, tmp_path)

    assert not (path / ".credentials.json").exists(), "the credential should be gone"
    assert (session / "abc.jsonl").read_text() == '{"type":"user"}\n'


def test_discarding_an_account_with_no_history_leaves_nothing_behind(tmp_path: Path) -> None:
    account_id, path = mint_account_dir(tmp_path)
    (path / "auth.json").write_text("{}")

    discard_account_dir(account_id, tmp_path)

    assert not path.exists()


def test_the_boot_sweep_leaves_a_kept_history_folder_alone(tmp_path: Path) -> None:
    """Otherwise the transcripts survive the delete and are swept one boot later."""
    account_id, path = mint_account_dir(tmp_path)
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    (path / "projects").mkdir()
    (path / "projects" / "a.jsonl").write_text("{}\n")
    delete_account(account_id, tmp_path)

    removed, dropped = reconcile(tmp_path)

    assert removed == () and dropped == ()
    assert (path / "projects" / "a.jsonl").exists()


def test_an_index_that_is_not_an_object_is_refused_not_crashed_on(tmp_path: Path) -> None:
    """`_write_index` has no fsync, so a hard host kill can leave a truncated file -- and
    boot calls `reconcile`, under a supervisor that restarts a million times."""
    path = index_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]")

    with pytest.raises(AccountError):
        read_index(tmp_path)


def test_the_lock_file_is_not_mistaken_for_an_account(tmp_path: Path) -> None:
    """It lives in the accounts root beside the folders, and the sweep removes everything
    the index does not name."""
    account_id, _ = mint_account_dir(tmp_path)
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)

    removed, dropped = reconcile(tmp_path)

    assert removed == () and dropped == ()
    assert (accounts_root(tmp_path) / "index.lock").exists()


def test_a_rename_changes_the_name_and_nothing_else(tmp_path: Path) -> None:
    """A rename is display only. If it touched the folder, the lane or the seq, it could
    strand a chat -- so this asserts on the whole row, not just the field that moved."""
    account_id, _ = mint_account_dir(tmp_path)
    before = commit_account(account_id, "anthropic", "Anthropic", tmp_path)

    after = rename_account(account_id, "Work", tmp_path)

    assert after == before.model_copy_update(to_update(before.field_ref().name, "Work"))
    assert account_dir(account_id, tmp_path).is_dir()
    (stored,) = read_index(tmp_path).accounts
    assert stored.name == "Work"


def test_a_name_is_stripped_and_can_be_cleared(tmp_path: Path) -> None:
    account_id, _ = mint_account_dir(tmp_path)
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)

    assert rename_account(account_id, "  Work  ", tmp_path).name == "Work"
    # "" is the way back to the provider's own name, so it is stored rather than refused.
    assert rename_account(account_id, "", tmp_path).name == ""


def test_renaming_an_account_that_is_not_there_raises(tmp_path: Path) -> None:
    with pytest.raises(AccountError):
        rename_account("nope", "Work", tmp_path)


def test_a_rename_leaves_every_other_account_untouched(tmp_path: Path) -> None:
    first, _ = mint_account_dir(tmp_path)
    commit_account(first, "anthropic", "Anthropic", tmp_path)
    second, _ = mint_account_dir(tmp_path)
    commit_account(second, "anthropic", "Anthropic", tmp_path)

    rename_account(first, "Work", tmp_path)

    names = [account.name for account in read_index(tmp_path).accounts]
    assert names == ["Work", ""]


def test_a_non_numeric_index_version_is_an_account_error_not_a_type_error(tmp_path: Path) -> None:
    """`{"version": null}` must not crash boot in a loop.

    `.get`'s default only covers an ABSENT key, so a present-but-null one reached
    `None > INDEX_VERSION` and raised TypeError -- which `main.py` does not catch, so
    supervisord restarted forever. It has to be the error boot already degrades on.
    """
    path = index_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for bad in ('{"version": null, "accounts": []}', '{"version": "2", "accounts": []}'):
        path.write_text(bad)
        with pytest.raises(AccountError):
            read_index(tmp_path)


def test_committing_an_account_onto_a_different_lane_is_refused(tmp_path: Path) -> None:
    """`Account.lane` is immutable, and this is where that is enforced.

    Silently keeping the old value let a re-auth on the wrong lane commit: the row still said
    anthropic while codex's config had been written into its folder.
    """
    account_id, _ = mint_account_dir(tmp_path)
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    with pytest.raises(AccountError):
        commit_account(account_id, "openai", "OpenAI", tmp_path)
    assert resolve_account(account_id, tmp_path).lane == "anthropic"


def test_a_credential_parked_by_an_older_build_is_put_back_at_boot(tmp_path: Path) -> None:
    account_id, _ = mint_account_dir(tmp_path)
    commit_account(account_id, "anthropic", "Anthropic", tmp_path)
    folder = account_dir(account_id, tmp_path)
    parked = folder / ".minds-reauth-backup"
    parked.mkdir()
    (parked / ".credentials.json").write_bytes(b"working-credential-4e71")
    # A file the interrupted re-auth wrote that did not exist before it.
    (folder / "settings.json").write_text("{}")
    (parked / "settings.json").write_bytes(b"")
    (parked / "settings.json.absent").write_bytes(b"")

    reconcile(tmp_path)

    assert not parked.exists()
    assert (folder / ".credentials.json").read_bytes() == b"working-credential-4e71"
    assert not (folder / "settings.json").exists()


def test_pinning_a_default_survives_later_launches_and_sign_ins(tmp_path: Path) -> None:
    """The pin is the user's; the mru moves under it without touching it."""
    pinned = _add(tmp_path, "anthropic", "Anthropic")
    set_default_account(pinned.id, True, tmp_path)
    later = _add(tmp_path, "google", "Gemini")
    set_mru(later.id, tmp_path)

    index = read_index(tmp_path)
    assert index.default_account == pinned.id
    assert index.mru == later.id


def _add_as_first_run_sign_in(home: Path, lane: str, display: str) -> Account:
    account_id, _ = mint_account_dir(home)
    return commit_account(account_id, lane, display, home, is_default_when_none_pinned=True)


def test_a_first_run_sign_in_pins_its_account_when_nothing_is_pinned(tmp_path: Path) -> None:
    """The provider connected first stays the default, though each later sign-in is the most recently used."""
    first = _add_as_first_run_sign_in(tmp_path, "anthropic", "Anthropic")
    second = _add_as_first_run_sign_in(tmp_path, "openai", "OpenAI")

    index = read_index(tmp_path)
    assert index.default_account == first.id
    assert index.mru == second.id
    assert choose_default_account(index) == first


def test_a_first_run_sign_in_leaves_a_pin_the_user_moved(tmp_path: Path) -> None:
    _add_as_first_run_sign_in(tmp_path, "anthropic", "Anthropic")
    chosen = _add_as_first_run_sign_in(tmp_path, "openai", "OpenAI")
    set_default_account(chosen.id, True, tmp_path)

    _add_as_first_run_sign_in(tmp_path, "google", "Gemini")

    assert read_index(tmp_path).default_account == chosen.id


def test_a_first_run_sign_in_pins_again_once_the_pinned_account_is_removed(tmp_path: Path) -> None:
    first = _add_as_first_run_sign_in(tmp_path, "anthropic", "Anthropic")
    delete_account(first.id, tmp_path)
    assert read_index(tmp_path).default_account is None

    replacement = _add_as_first_run_sign_in(tmp_path, "openai", "OpenAI")

    assert read_index(tmp_path).default_account == replacement.id


def test_signing_in_again_during_the_first_run_pins_an_unpinned_account(tmp_path: Path) -> None:
    """A re-authentication is a commit like any other: with nothing pinned, the account it lands in is pinned."""
    account = _add(tmp_path, "anthropic", "Anthropic")
    assert read_index(tmp_path).default_account is None

    commit_account(account.id, "anthropic", "Anthropic", tmp_path, is_default_when_none_pinned=True)

    assert read_index(tmp_path).default_account == account.id


def test_a_sign_in_outside_the_first_run_pins_nothing(tmp_path: Path) -> None:
    _add(tmp_path, "anthropic", "Anthropic")
    later = _add(tmp_path, "openai", "OpenAI")

    index = read_index(tmp_path)
    assert index.default_account is None
    assert choose_default_account(index) == later


def test_unpinning_clears_the_default_only_when_it_is_the_pinned_one(tmp_path: Path) -> None:
    pinned = _add(tmp_path, "anthropic", "Anthropic")
    other = _add(tmp_path, "google", "Gemini")
    set_default_account(pinned.id, True, tmp_path)

    set_default_account(other.id, False, tmp_path)
    assert read_index(tmp_path).default_account == pinned.id

    set_default_account(pinned.id, False, tmp_path)
    assert read_index(tmp_path).default_account is None


def test_pinning_an_unknown_account_raises(tmp_path: Path) -> None:
    with pytest.raises(AccountError):
        set_default_account("nope", True, tmp_path)


def test_delete_clears_a_default_pointing_at_the_deleted_account(tmp_path: Path) -> None:
    keeper = _add(tmp_path, "anthropic", "Anthropic")
    doomed = _add(tmp_path, "google", "Gemini")
    set_default_account(doomed.id, True, tmp_path)

    delete_account(doomed.id, tmp_path)
    assert read_index(tmp_path).default_account is None

    set_default_account(keeper.id, True, tmp_path)
    delete_account(_add(tmp_path, "openai", "OpenAI").id, tmp_path)
    assert read_index(tmp_path).default_account == keeper.id


def test_reconcile_clears_a_default_pointing_at_a_dropped_row(tmp_path: Path) -> None:
    broken = _add(tmp_path, "openai", "OpenAI")
    set_default_account(broken.id, True, tmp_path)
    shutil.rmtree(account_dir(broken.id, tmp_path))

    reconcile(tmp_path)

    assert read_index(tmp_path).default_account is None


def test_an_index_from_the_previous_version_reads_and_is_rewritten_at_the_current_one(tmp_path: Path) -> None:
    """A workspace updating into this build carries a version-1 index with no default; it must
    read as an index with no pin, and the next write must stamp the version an older build
    would refuse by, rather than leave a field that build cannot parse under a version it trusts."""
    account = _add(tmp_path, "anthropic", "Anthropic")
    payload = json.loads(index_path(tmp_path).read_text())
    del payload["default_account"]
    payload["version"] = INDEX_VERSION - 1
    index_path(tmp_path).write_text(json.dumps(payload))

    assert read_index(tmp_path).default_account is None
    set_default_account(account.id, True, tmp_path)

    rewritten = json.loads(index_path(tmp_path).read_text())
    assert rewritten["version"] == INDEX_VERSION
    assert rewritten["default_account"] == account.id


# The workspace's create defaults, derived from the index


def _written_type() -> str | None:
    return read_create_defaults_type(create_defaults_path())


def _written_create_section() -> dict[str, object]:
    return tomllib.loads(create_defaults_path().read_text())["commands"]["create"]


def test_committing_an_account_writes_the_create_defaults_for_it(tmp_path: Path) -> None:
    """Every index write rewrites the file, so signing in is enough for the next unqualified create."""
    assert _written_type() is None

    account = _add(tmp_path, "anthropic", "Anthropic")

    section = _written_create_section()
    assert section["type"] == "claude"
    assert section["label__extend"] == [f"account={account.id}"]
    assert section["env__extend"] == [f"CLAUDE_CONFIG_DIR={account_dir(account.id, tmp_path)}"]


def test_the_create_defaults_follow_the_pin_then_the_mru_then_the_oldest(tmp_path: Path) -> None:
    """The same rule the picker shows and `resolve_binding` applies; a disagreement means an
    app-launched chat and a New Tab chat start seconds apart on different providers."""
    oldest = _add(tmp_path, "anthropic", "Anthropic")
    recent = _add(tmp_path, "openai", "OpenAI")
    assert _written_type() == "codex"

    set_mru(oldest.id, tmp_path)
    assert _written_type() == "claude"

    set_default_account(recent.id, True, tmp_path)
    assert _written_type() == "codex"
    set_mru(oldest.id, tmp_path)
    assert _written_type() == "codex"

    set_default_account(recent.id, False, tmp_path)
    assert _written_type() == "claude"


def test_a_pinned_account_on_a_lane_this_build_lacks_is_skipped_for_the_defaults(tmp_path: Path) -> None:
    stale = _add(tmp_path, "a-lane-from-the-future", "Mystery")
    usable = _add(tmp_path, "google", "Gemini")
    set_default_account(stale.id, True, tmp_path)

    assert _written_type() == "antigravity"
    assert _written_create_section()["label__extend"] == [f"account={usable.id}"]


def test_deleting_the_last_usable_account_removes_the_create_defaults(tmp_path: Path) -> None:
    """A stale file would bind the next create to a folder that is gone, which fails without saying signed-out."""
    account = _add(tmp_path, "anthropic", "Anthropic")
    assert create_defaults_path().exists()

    delete_account(account.id, tmp_path)

    assert not create_defaults_path().exists()


def test_the_boot_sweep_regenerates_the_create_defaults_from_what_survives(tmp_path: Path) -> None:
    kept = _add(tmp_path, "openai", "OpenAI")
    gone = _add(tmp_path, "anthropic", "Anthropic")
    assert _written_type() == "claude"
    shutil.rmtree(account_dir(gone.id, tmp_path))

    reconcile(tmp_path)

    assert _written_type() == "codex"
    assert _written_create_section()["label__extend"] == [f"account={kept.id}"]


def test_regenerating_writes_the_file_for_an_index_that_predates_it(tmp_path: Path) -> None:
    """A workspace updated onto this build has accounts but no file; boot's regeneration is what reaches it."""
    account = _add(tmp_path, "anthropic", "Anthropic")
    create_defaults_path().unlink()

    regenerate_create_defaults(tmp_path)

    assert _written_create_section()["label__extend"] == [f"account={account.id}"]


def test_an_accounts_credential_kind_is_what_its_sign_in_stamped_and_unknown_otherwise(tmp_path: Path) -> None:
    stamped_id, _ = mint_account_dir(tmp_path)
    commit_account(stamped_id, "anthropic", "Anthropic", tmp_path)
    stamp_credential_kind(stamped_id, ProviderCredentialKind.SUBSCRIPTION, tmp_path)
    unstamped_id, _ = mint_account_dir(tmp_path)
    commit_account(unstamped_id, "openai", "OpenAI", tmp_path)
    uncommitted_id, _ = mint_account_dir(tmp_path)
    stamp_credential_kind(uncommitted_id, ProviderCredentialKind.API_KEY, tmp_path)

    assert read_credential_kind(stamped_id, tmp_path) is ProviderCredentialKind.SUBSCRIPTION
    assert read_credential_kind(unstamped_id, tmp_path) is ProviderCredentialKind.UNKNOWN
    # Only an account the index holds is read, so an id from a request is never joined into a path it names.
    assert read_credential_kind(uncommitted_id, tmp_path) is ProviderCredentialKind.UNKNOWN
    assert read_credential_kind("../elsewhere", tmp_path) is ProviderCredentialKind.UNKNOWN
    (account_dir(stamped_id, tmp_path) / CREDENTIAL_KIND_FILENAME).write_text("oauth", encoding="utf-8")
    assert read_credential_kind(stamped_id, tmp_path) is ProviderCredentialKind.UNKNOWN


def test_an_unreadable_index_is_told_apart_from_a_missing_account(tmp_path: Path) -> None:
    index_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    index_path(tmp_path).write_text("{not json")

    with pytest.raises(AccountError) as unreadable:
        resolve_account("any", tmp_path)

    assert unreadable.value.user_facing_message == "Imbue Studio couldn't read this workspace's accounts."
    # An index that cannot be read is a fault, where a signed-out account is ordinary.
    assert unreadable.value.is_routine is False
