import json
from pathlib import Path

import pytest

from ai_integration.account_index import (
    INDEX_VERSION,
    Account,
    AccountIndex,
    UnreadableAccountIndexError,
    _find_accounts_root,
    account_label,
    accounts_root,
    choose_default_account,
    find_accounts_root,
    number_accounts,
    numbered_provider,
    parse_account_index,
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


@pytest.mark.parametrize(
    "contents",
    [
        contents
        for name, contents in UNREADABLE_INDEX_CONTENTS.items()
        if name != "not-utf8"
    ],
    ids=[name for name in UNREADABLE_INDEX_CONTENTS if name != "not-utf8"],
)
def test_index_text_read_elsewhere_is_refused_as_the_reader_refuses_it_naming_its_path(
    contents: bytes,
) -> None:
    where_it_was_read = Path("/elsewhere/.minds/accounts/index.json")

    with pytest.raises(UnreadableAccountIndexError) as raised:
        parse_account_index(contents.decode("utf-8"), where_it_was_read)

    assert str(where_it_was_read) in str(raised.value)


def test_index_text_read_elsewhere_parses_as_the_reader_reads_it(
    tmp_path: Path,
) -> None:
    (tmp_path / "index.json").write_bytes(WELL_FORMED_INDEX_CONTENTS)

    assert parse_account_index(
        WELL_FORMED_INDEX_CONTENTS.decode("utf-8"), tmp_path / "index.json"
    ) == read_account_index(tmp_path)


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


def _row(account_id: str, lane: str, display: str, name: str = "") -> Account:
    return Account(id=account_id, lane=lane, seq=1, display=display, name=name)


_ROWS = (
    _row("x1", "future-lane", "Future"),
    _row("a1", "anthropic", "Anthropic"),
    _row("o1", "openai", "OpenAI"),
    _row("a2", "anthropic", "Anthropic"),
    _row("k1", "api-key", "Groq"),
)


@pytest.mark.parametrize(
    ("default_account", "mru", "lanes", "expected"),
    [
        pytest.param("a2", "o1", None, "a2", id="pinned"),
        pytest.param(None, "o1", None, "o1", id="most-recently-used"),
        pytest.param(None, None, None, "a1", id="oldest-on-a-known-lane"),
        pytest.param("x1", "x1", None, "a1", id="pin-and-mru-on-an-unknown-lane"),
        pytest.param("gone", "k1", None, "k1", id="pin-on-no-account"),
        pytest.param("o1", "a2", ("anthropic",), "a2", id="pin-outside-the-lanes"),
        pytest.param(None, "o1", ("anthropic",), "a1", id="mru-outside-the-lanes"),
        pytest.param(None, None, ("api-key", "openai"), "o1", id="oldest-on-the-lanes"),
        pytest.param(None, None, ("google",), None, id="no-account-on-the-lanes"),
    ],
)
def test_the_default_account_is_the_pinned_else_the_most_recent_else_the_oldest(
    default_account: str | None,
    mru: str | None,
    lanes: tuple[str, ...] | None,
    expected: str | None,
) -> None:
    index = AccountIndex(accounts=_ROWS, mru=mru, default_account=default_account)

    chosen = (
        choose_default_account(index)
        if lanes is None
        else choose_default_account(index, lanes=lanes)
    )

    assert (None if chosen is None else chosen.id) == expected


@pytest.mark.parametrize(
    ("default_account", "mru", "lanes", "expected"),
    [
        pytest.param("a2", "o1", None, "a2", id="pinned"),
        pytest.param(None, "o1", None, "a1", id="most-recently-used-passed-over"),
        pytest.param("x1", "o1", None, "a1", id="pin-on-an-unknown-lane"),
        pytest.param("o1", "a2", ("anthropic",), "a1", id="pin-outside-the-lanes"),
        pytest.param(None, None, ("google",), None, id="no-account-on-the-lanes"),
    ],
)
def test_the_default_account_for_code_is_the_pinned_else_the_oldest(
    default_account: str | None,
    mru: str | None,
    lanes: tuple[str, ...] | None,
    expected: str | None,
) -> None:
    index = AccountIndex(accounts=_ROWS, mru=mru, default_account=default_account)

    chosen = (
        choose_default_account(index, is_mru_counted=False)
        if lanes is None
        else choose_default_account(index, lanes=lanes, is_mru_counted=False)
    )

    assert (None if chosen is None else chosen.id) == expected


def test_an_index_with_no_account_on_a_known_lane_has_no_default() -> None:
    index = AccountIndex(accounts=(_row("x1", "future-lane", "Future"),), mru="x1")

    assert choose_default_account(index) is None


def test_the_number_sits_on_the_provider_noun_from_the_second_on() -> None:
    """It has to: every surface draws the provider and the harness as two spans, so a number trailing the composed label has nowhere to be drawn."""
    assert numbered_provider("Anthropic", 1) == "Anthropic"
    assert numbered_provider("Anthropic", 2) == "Anthropic 2"


def test_an_account_label_names_the_provider_its_number_and_the_harness() -> None:
    assert account_label("Anthropic", "claude", 1) == "Anthropic (Claude Code)"
    assert account_label("Anthropic", "claude", 2) == "Anthropic 2 (Claude Code)"
    # A key's account names the key's provider, not the words "API key".
    assert account_label("OpenRouter", "pi-coding", 1) == "OpenRouter (Pi)"


def test_accounts_are_numbered_by_what_their_label_says_and_an_unknown_lane_is_left_out() -> (
    None
):
    rows = (
        _row("x1", "future-lane", "Future"),
        _row("a1", "anthropic", "Anthropic"),
        _row("r1", "openrouter", "OpenRouter"),
        _row("k1", "api-key", "OpenRouter"),
        _row("k2", "api-key", "Groq"),
        _row("a2", "anthropic", "Anthropic"),
        _row("a3", "anthropic", "Anthropic", name="Work"),
        _row("o1", "openai", "OpenAI", name="Work"),
        _row("g1", "google", "Google"),
        _row("x2", "grok", "Grok"),
    )

    assert [
        (numbered.account.id, numbered.harness, numbered.number, numbered.label)
        for numbered in number_accounts(rows)
    ] == [
        ("a1", "claude", 1, "Anthropic (Claude Code)"),
        ("r1", "pi-coding", 1, "OpenRouter (Pi)"),
        ("k1", "pi-coding", 2, "OpenRouter 2 (Pi)"),
        ("k2", "pi-coding", 1, "Groq (Pi)"),
        ("a2", "claude", 2, "Anthropic 2 (Claude Code)"),
        ("a3", "claude", 1, "Work (Claude Code)"),
        ("o1", "codex", 1, "Work (Codex)"),
        ("g1", "antigravity", 1, "Google (Antigravity CLI)"),
        ("x2", "grok", 1, "Grok (Grok Build)"),
    ]
