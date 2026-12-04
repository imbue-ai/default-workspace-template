import json
from pathlib import Path

import pytest

from ai_integration.account_index import (
    INDEX_VERSION,
    Account,
    AccountIndex,
    UnreadableAccountIndexError,
    _find_accounts_root,
    accounts_root,
    find_accounts_root,
    read_account_index,
)
from ai_integration.errors import NoUsableAccountError
from ai_integration.testing import (
    UNREADABLE_INDEX_CONTENTS,
    WELL_FORMED_INDEX_CONTENTS,
    write_ai_accounts,
)


def test_a_missing_index_reads_as_an_empty_index_at_the_current_version(
    tmp_path: Path,
) -> None:
    index = read_account_index(tmp_path)

    assert index == AccountIndex(
        version=INDEX_VERSION, accounts=(), mru=None, default_account=None
    )


def test_an_index_reads_every_field_of_every_account(tmp_path: Path) -> None:
    root = write_ai_accounts(
        tmp_path,
        [("a1", "anthropic", "Anthropic"), ("k1", "api-key", "Groq")],
        mru="k1",
        default_account="a1",
    )

    assert read_account_index(root) == AccountIndex(
        version=INDEX_VERSION,
        accounts=(
            Account(id="a1", lane="anthropic", seq=1, display="Anthropic", name=""),
            Account(id="k1", lane="api-key", seq=2, display="Groq", name=""),
        ),
        mru="k1",
        default_account="a1",
    )


def test_the_index_the_unreadable_ones_are_made_from_reads(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_bytes(WELL_FORMED_INDEX_CONTENTS)

    assert read_account_index(tmp_path).accounts == (
        Account(id="a1", lane="anthropic", seq=1, display="Anthropic"),
    )


def test_a_version_1_index_reads_with_no_default_account(tmp_path: Path) -> None:
    row = {"id": "a1", "lane": "anthropic", "seq": 1, "display": "Anthropic"}
    (tmp_path / "index.json").write_text(
        json.dumps({"version": 1, "accounts": [row], "mru": "a1"})
    )

    index = read_account_index(tmp_path)

    assert index.version == 1
    assert index.default_account is None
    assert index.mru == "a1"
    assert index.accounts[0].name == ""


@pytest.mark.parametrize(
    "contents",
    list(UNREADABLE_INDEX_CONTENTS.values()),
    ids=list(UNREADABLE_INDEX_CONTENTS),
)
def test_an_index_that_cannot_be_read_whole_is_refused(
    tmp_path: Path, contents: bytes
) -> None:
    (tmp_path / "index.json").write_bytes(contents)

    with pytest.raises(UnreadableAccountIndexError) as raised:
        read_account_index(tmp_path)

    assert isinstance(raised.value, NoUsableAccountError)
    assert str(tmp_path / "index.json") in str(raised.value)


def test_a_newer_index_is_refused_naming_both_versions(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_bytes(UNREADABLE_INDEX_CONTENTS["newer-version"])

    with pytest.raises(
        UnreadableAccountIndexError,
        match=f"version {INDEX_VERSION + 1}, but this build understands {INDEX_VERSION}",
    ):
        read_account_index(tmp_path)


def test_a_folder_where_the_index_should_be_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / "index.json").mkdir()

    with pytest.raises(UnreadableAccountIndexError, match="is unreadable"):
        read_account_index(tmp_path)


def test_accounts_root_honours_the_override_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(tmp_path / "elsewhere"))

    assert accounts_root() == tmp_path / "elsewhere"


@pytest.mark.parametrize(
    ("homes_holding_an_index", "found_home"),
    [
        ((), "relocated"),
        (("relocated",), "relocated"),
        (("relocated", "passwd"), "relocated"),
        (("passwd",), "passwd"),
    ],
)
def test_only_the_finder_moves_to_the_passwd_home_and_only_when_it_alone_holds_an_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    homes_holding_an_index: tuple[str, ...],
    found_home: str,
) -> None:
    monkeypatch.delenv("MINDS_ACCOUNTS_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "relocated"))
    for home in homes_holding_an_index:
        write_ai_accounts(tmp_path / home / ".minds" / "accounts", [])

    assert (
        _find_accounts_root(tmp_path / "passwd")
        == tmp_path / found_home / ".minds" / "accounts"
    )
    assert accounts_root() == tmp_path / "relocated" / ".minds" / "accounts"


def test_find_accounts_root_honours_the_override_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(tmp_path / "elsewhere"))
    write_ai_accounts(tmp_path / "passwd" / ".minds" / "accounts", [])

    assert find_accounts_root() == tmp_path / "elsewhere"
    assert _find_accounts_root(tmp_path / "passwd") == tmp_path / "elsewhere"


def test_find_accounts_root_is_in_home_when_home_holds_the_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_ACCOUNTS_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    write_ai_accounts(tmp_path / ".minds" / "accounts", [])

    assert find_accounts_root() == tmp_path / ".minds" / "accounts"


def test_find_accounts_root_is_in_home_with_no_passwd_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_ACCOUNTS_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    assert _find_accounts_root(None) == tmp_path / ".minds" / "accounts"


def test_find_accounts_root_passes_over_an_accounts_folder_it_cannot_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_ACCOUNTS_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "relocated"))
    locked = tmp_path / "relocated" / ".minds" / "accounts"
    locked.mkdir(parents=True)
    write_ai_accounts(tmp_path / "passwd" / ".minds" / "accounts", [])
    locked.chmod(0)
    try:
        found = _find_accounts_root(tmp_path / "passwd")
    finally:
        locked.chmod(0o700)

    assert found == tmp_path / "passwd" / ".minds" / "accounts"
