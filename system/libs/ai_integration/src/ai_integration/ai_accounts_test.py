import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from ai_integration.ai_accounts import (
    AIAccount,
    AICredentialKind,
    list_ai_accounts,
    list_ai_providers,
    read_ai_credential,
    resolve_ai_account,
    resolve_provider_account,
)
from ai_integration.data_types import AIBilling, AIProvider, AIProviderListing
from ai_integration.errors import (
    NoUsableAccountError,
    UnsupportedProviderError,
)
from ai_integration.testing import (
    UNREADABLE_INDEX_CONTENTS,
    write_agy_gemini_api_key,
    write_agy_gemini_base_url,
    write_agy_sign_in,
    write_ai_accounts,
    write_grok_sign_in,
    write_pi_key,
)

_ANTHROPIC_ROW = ("a1", "anthropic", "Anthropic")
_OPENAI_ROW = ("o1", "openai", "OpenAI")
_GOOGLE_ROW = ("g1", "google", "Google")
_OPENROUTER_ROW = ("r1", "openrouter", "OpenRouter")
_OPENCODE_GO_ROW = ("c1", "opencode-go", "Opencode Go")
_ANTHROPIC_KEY_OPTION_ROW = ("k1", "api-key", "Anthropic")
_KEY_OPTION_ROW = ("k2", "api-key", "Groq")
_UNKNOWN_ROW = ("x1", "future-lane", "Future")
_GROK_ROW = ("g2", "grok", "Grok")
_ROWS_CODE_CANNOT_CALL = pytest.mark.parametrize(
    "uncallable_row", [pytest.param(_UNKNOWN_ROW, id="unknown-lane")]
)


def _account(tmp_path: Path, provider: AIProvider) -> AIAccount:
    account_dir = tmp_path / "accounts" / "acct"
    account_dir.mkdir(parents=True)
    return AIAccount(
        account_id="acct", provider=provider, account_dir=account_dir, label="Mine"
    )


def test_default_account_is_the_pinned_supported_account(tmp_path: Path) -> None:
    root = write_ai_accounts(
        tmp_path, [_ANTHROPIC_ROW, _OPENAI_ROW], mru="a1", default_account="o1"
    )

    account = resolve_ai_account(None, root)

    assert account.account_id == "o1"
    assert account.provider is AIProvider.OPENAI
    assert account.account_dir == root / "o1"


def test_default_account_passes_over_the_most_recently_used(tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path, [_ANTHROPIC_ROW, _OPENAI_ROW], mru="o1")

    assert resolve_ai_account(None, root).account_id == "a1"


def test_default_account_falls_back_to_the_oldest_account(tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path, [_GOOGLE_ROW, _ANTHROPIC_ROW])

    assert resolve_ai_account(None, root).account_id == "g1"


@pytest.mark.parametrize(
    ("default_account", "mru", "expected"),
    [
        pytest.param("g1", "a1", "g1", id="pinned-google-account"),
        pytest.param("r1", "o1", "r1", id="pinned-openrouter-account"),
        pytest.param("k2", "o1", "k2", id="pinned-key-from-the-api-key-option"),
        pytest.param(None, None, "c1", id="oldest-is-opencode-go"),
    ],
)
def test_default_account_considers_every_lane(
    tmp_path: Path, default_account: str | None, mru: str | None, expected: str
) -> None:
    root = write_ai_accounts(
        tmp_path,
        [
            _OPENCODE_GO_ROW,
            _ANTHROPIC_ROW,
            _OPENAI_ROW,
            _GOOGLE_ROW,
            _OPENROUTER_ROW,
            _KEY_OPTION_ROW,
        ],
        mru=mru,
        default_account=default_account,
    )

    assert resolve_ai_account(None, root).account_id == expected


@_ROWS_CODE_CANNOT_CALL
def test_default_account_skips_an_account_code_cannot_call(
    tmp_path: Path, uncallable_row: tuple[str, str, str]
) -> None:
    root = write_ai_accounts(
        tmp_path, [uncallable_row, _ANTHROPIC_ROW], mru="x1", default_account="x1"
    )

    assert resolve_ai_account(None, root).account_id == "a1"


@pytest.mark.parametrize(
    "lane",
    ["anthropic", "openai", "google", "grok", "opencode-go", "openrouter", "api-key"],
)
def test_each_lane_resolves_to_its_account_type(lane: str, tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path, [("acct", lane, "Mine")])

    assert resolve_ai_account("acct", root).provider is AIProvider(lane)


@_ROWS_CODE_CANNOT_CALL
def test_named_account_code_cannot_call_raises_unsupported_provider_naming_it(
    tmp_path: Path, uncallable_row: tuple[str, str, str]
) -> None:
    _, lane, display = uncallable_row
    root = write_ai_accounts(tmp_path, [_ANTHROPIC_ROW, uncallable_row])

    with pytest.raises(
        UnsupportedProviderError, match=f"{display}.*not supported yet"
    ) as raised:
        resolve_ai_account("x1", root)

    assert raised.value.lane == lane


@_ROWS_CODE_CANNOT_CALL
def test_only_accounts_code_cannot_call_raise_no_usable_account_naming_them(
    tmp_path: Path, uncallable_row: tuple[str, str, str]
) -> None:
    root = write_ai_accounts(
        tmp_path, [uncallable_row, ("x2", "other-lane", "Other")], mru="x1"
    )

    with pytest.raises(NoUsableAccountError, match=rf"\({uncallable_row[2]}, Other\)"):
        resolve_ai_account(None, root)


def test_named_account_is_used_over_the_pinned_one(tmp_path: Path) -> None:
    root = write_ai_accounts(
        tmp_path, [_ANTHROPIC_ROW, _OPENAI_ROW], default_account="o1"
    )

    account = resolve_ai_account("a1", root)

    assert account.account_id == "a1"
    assert account.provider is AIProvider.ANTHROPIC


def test_unknown_account_id_raises_no_usable_account(tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path, [_ANTHROPIC_ROW])

    with pytest.raises(NoUsableAccountError, match="acct-gone"):
        resolve_ai_account("acct-gone", root)


def test_missing_index_raises_no_usable_account(tmp_path: Path) -> None:
    with pytest.raises(NoUsableAccountError, match="No AI account is signed in"):
        resolve_ai_account(None, tmp_path)


def test_empty_index_raises_no_usable_account(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_text(json.dumps({"accounts": []}))

    with pytest.raises(NoUsableAccountError, match="No AI account is signed in"):
        resolve_ai_account(None, tmp_path)


def test_unreadable_index_raises_no_usable_account(tmp_path: Path) -> None:
    (tmp_path / "index.json").write_text("{not json")

    with pytest.raises(NoUsableAccountError, match="unreadable"):
        resolve_ai_account(None, tmp_path)


@pytest.mark.parametrize(
    "read",
    [
        pytest.param(lambda root: resolve_ai_account(None, root), id="default"),
        pytest.param(lambda root: resolve_ai_account("a1", root), id="named"),
        pytest.param(
            lambda root: resolve_provider_account(AIProvider.ANTHROPIC, root),
            id="provider",
        ),
        pytest.param(
            lambda root: list_ai_accounts(root, anthropic_snapshot_path=""),
            id="accounts-listing",
        ),
        pytest.param(
            lambda root: list_ai_providers(root, anthropic_snapshot_path=""),
            id="providers-listing",
        ),
    ],
)
def test_an_index_from_a_newer_version_raises_no_usable_account(
    tmp_path: Path, read: Callable[[Path], object]
) -> None:
    (tmp_path / "a1").mkdir()
    (tmp_path / "index.json").write_bytes(UNREADABLE_INDEX_CONTENTS["newer-version"])

    with pytest.raises(NoUsableAccountError, match="this build understands"):
        read(tmp_path)


def test_account_without_a_folder_raises_no_usable_account(tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path, [_ANTHROPIC_ROW])
    shutil.rmtree(root / "a1")

    with pytest.raises(NoUsableAccountError, match="sign in to it again"):
        resolve_ai_account(None, root)


def test_list_ai_accounts_marks_support_billing_and_the_default(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [
            _GOOGLE_ROW,
            _ANTHROPIC_ROW,
            _OPENAI_ROW,
            _OPENCODE_GO_ROW,
            _KEY_OPTION_ROW,
            _UNKNOWN_ROW,
        ],
        mru="o1",
    )
    (root / "a1" / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-settings"}})
    )
    write_pi_key(root / "c1", "opencode-go")
    write_pi_key(root / "k2", "groq")

    listing = list_ai_accounts(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert [(row.account_id, row.is_supported, row.billing) for row in listing] == [
        ("g1", True, None),
        ("a1", True, AIBilling.API_KEY),
        ("o1", True, None),
        ("c1", True, AIBilling.SUBSCRIPTION),
        ("k2", True, AIBilling.API_KEY),
        ("x1", False, None),
    ]
    assert [row.account_id for row in listing if row.is_default] == ["g1"]
    assert resolve_ai_account(None, root).account_id == "g1"


def test_list_ai_accounts_labels_accounts_as_the_chat_does(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [
            _ANTHROPIC_ROW,
            _OPENAI_ROW,
            ("a2", "anthropic", "Anthropic"),
            _ANTHROPIC_KEY_OPTION_ROW,
            _OPENROUTER_ROW,
            ("k3", "api-key", "OpenRouter"),
            _UNKNOWN_ROW,
        ],
    )

    listing = list_ai_accounts(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert [(row.account_id, row.label) for row in listing] == [
        ("a1", "Anthropic (Claude Code)"),
        ("o1", "OpenAI (Codex)"),
        ("a2", "Anthropic 2 (Claude Code)"),
        ("k1", "Anthropic (Pi)"),
        ("r1", "OpenRouter (Pi)"),
        ("k3", "OpenRouter 2 (Pi)"),
        ("x1", "Future"),
    ]
    assert resolve_ai_account("a2", root).label == "Anthropic 2 (Claude Code)"
    assert resolve_provider_account("openrouter", root).label == "OpenRouter (Pi)"


def test_list_ai_accounts_lists_a_signed_in_grok_account_as_a_subscription(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [_GROK_ROW, ("g3", "grok", "Grok"), _ANTHROPIC_ROW],
        default_account="g2",
    )
    write_grok_sign_in(root / "g2")

    listing = list_ai_accounts(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert [
        (row.account_id, row.label, row.is_supported, row.is_default, row.billing)
        for row in listing
    ] == [
        ("g2", "Grok (Grok Build)", True, True, AIBilling.SUBSCRIPTION),
        ("g3", "Grok 2 (Grok Build)", True, False, None),
        ("a1", "Anthropic (Claude Code)", True, False, AIBilling.SUBSCRIPTION),
    ]


def test_list_ai_accounts_labels_an_unknown_lanes_accounts_by_name_numbered_on_the_lane(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [
            _UNKNOWN_ROW,
            ("x2", "future-lane", "Future"),
            ("x3", "future-lane", "Future"),
            ("y1", "other-lane", "Future"),
        ],
    )
    index_path = root / "index.json"
    index = json.loads(index_path.read_text())
    index["accounts"][1]["name"] = "Work"
    index_path.write_text(json.dumps(index))

    listing = list_ai_accounts(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert [(row.account_id, row.label) for row in listing] == [
        ("x1", "Future"),
        ("x2", "Work"),
        ("x3", "Future 2"),
        ("y1", "Future"),
    ]


def test_list_ai_accounts_without_an_index_is_empty(tmp_path: Path) -> None:
    assert (
        list_ai_accounts(tmp_path, anthropic_snapshot_path=str(tmp_path / "none.env"))
        == []
    )


@pytest.mark.parametrize(
    ("default_account", "mru", "expected"),
    [
        pytest.param("o3", "o2", "o3", id="pinned-account-of-the-provider"),
        pytest.param("a1", "o2", "o1", id="most-recent-of-the-provider-passed-over"),
        pytest.param("a1", "a1", "o1", id="oldest-of-the-provider"),
        pytest.param(None, None, "o1", id="nothing-pinned-or-used"),
    ],
)
@pytest.mark.parametrize("provider", [AIProvider.OPENAI, "openai"])
def test_provider_account_is_chosen_among_that_providers_accounts_like_the_default(
    tmp_path: Path,
    provider: AIProvider | str,
    default_account: str | None,
    mru: str | None,
    expected: str,
) -> None:
    root = write_ai_accounts(
        tmp_path,
        [
            _ANTHROPIC_ROW,
            _OPENAI_ROW,
            ("o2", "openai", "OpenAI"),
            ("o3", "openai", "OpenAI"),
        ],
        mru=mru,
        default_account=default_account,
    )

    account = resolve_provider_account(provider, root)

    assert account.account_id == expected
    assert account.provider is AIProvider.OPENAI
    assert account.account_dir == root / expected


def test_provider_account_on_the_api_key_lane_is_its_oldest_key_whatever_was_used_last(
    tmp_path: Path,
) -> None:
    root = write_ai_accounts(
        tmp_path,
        [_KEY_OPTION_ROW, _ANTHROPIC_ROW, _ANTHROPIC_KEY_OPTION_ROW],
        mru="k1",
        default_account="a1",
    )

    assert resolve_provider_account("api-key", root).account_id == "k2"


@pytest.mark.parametrize("is_index_written", [True, False])
def test_provider_without_an_account_raises_no_usable_account_naming_it(
    tmp_path: Path, is_index_written: bool
) -> None:
    root = (
        write_ai_accounts(tmp_path, [_ANTHROPIC_ROW, _UNKNOWN_ROW], mru="a1")
        if is_index_written
        else tmp_path
    )

    with pytest.raises(
        NoUsableAccountError,
        match="^No OpenAI account is signed in to this workspace;",
    ):
        resolve_provider_account(AIProvider.OPENAI, root)


@pytest.mark.parametrize("provider", ["mistral", "Anthropic", "future-lane"])
def test_unknown_provider_raises_unsupported_provider_naming_it(
    tmp_path: Path, provider: str
) -> None:
    root = write_ai_accounts(tmp_path, [_ANTHROPIC_ROW, _UNKNOWN_ROW])

    with pytest.raises(
        UnsupportedProviderError,
        match=f"no provider called '{provider}'; pass one of anthropic, openai, google, grok, opencode-go, openrouter, api-key",
    ) as raised:
        resolve_provider_account(provider, root)

    assert raised.value.lane == provider


def test_grok_provider_resolves_to_the_grok_account(tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path, [_ANTHROPIC_ROW, _GROK_ROW])

    account = resolve_provider_account("grok", root)

    assert (account.account_id, account.provider, account.label) == (
        "g2",
        AIProvider.GROK,
        "Grok (Grok Build)",
    )


def _listing_tuples(
    listing: list[AIProviderListing],
) -> list[tuple[AIProvider, str, str, AIBilling, bool]]:
    return [
        (row.provider, row.label, row.account_id, row.billing, row.is_default)
        for row in listing
    ]


def test_list_ai_providers_without_an_index_is_empty(tmp_path: Path) -> None:
    assert (
        list_ai_providers(tmp_path, anthropic_snapshot_path=str(tmp_path / "none.env"))
        == []
    )


def test_list_ai_providers_lists_one_provider_with_its_account(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [_ANTHROPIC_ROW])
    (root / "a1" / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-settings"}})
    )

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert _listing_tuples(listing) == [
        (AIProvider.ANTHROPIC, "Anthropic", "a1", AIBilling.API_KEY, True)
    ]


def test_list_ai_providers_lists_every_provider_in_index_order_agreeing_with_provider_calls(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [_GOOGLE_ROW, _ANTHROPIC_ROW, _OPENAI_ROW, _OPENCODE_GO_ROW, _KEY_OPTION_ROW],
        mru="o1",
    )
    write_agy_sign_in(root / "g1")
    (root / "o1" / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai"})
    )
    write_pi_key(root / "c1", "opencode-go")
    write_pi_key(root / "k2", "groq")

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert _listing_tuples(listing) == [
        (AIProvider.GOOGLE, "Google", "g1", AIBilling.SUBSCRIPTION, True),
        (AIProvider.ANTHROPIC, "Anthropic", "a1", AIBilling.SUBSCRIPTION, False),
        (AIProvider.OPENAI, "OpenAI", "o1", AIBilling.API_KEY, False),
        (AIProvider.OPENCODE_GO, "Opencode Go", "c1", AIBilling.SUBSCRIPTION, False),
        (AIProvider.API_KEY, "Groq", "k2", AIBilling.API_KEY, False),
    ]
    assert [
        resolve_provider_account(row.provider, root).account_id for row in listing
    ] == [row.account_id for row in listing]


def test_a_google_account_on_a_gemini_api_key_is_listed_as_billed_per_token(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts", [_GOOGLE_ROW, ("g2", "google", "Google")]
    )
    write_agy_gemini_api_key(root / "g1", "AIza-account-key-8114")
    write_agy_sign_in(root / "g2")

    accounts = list_ai_accounts(root, anthropic_snapshot_path=anthropic_snapshot_path)
    providers = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert [(row.account_id, row.billing) for row in accounts] == [
        ("g1", AIBilling.API_KEY),
        ("g2", AIBilling.SUBSCRIPTION),
    ]
    assert _listing_tuples(providers) == [
        (AIProvider.GOOGLE, "Google", "g1", AIBilling.API_KEY, True)
    ]


def test_list_ai_providers_names_the_pinned_second_account_of_a_provider_where_its_first_account_sits(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [_ANTHROPIC_ROW, _OPENAI_ROW, ("a2", "anthropic", "Anthropic")],
        mru="o1",
        default_account="a2",
    )
    (root / "o1" / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "x"}})
    )

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert _listing_tuples(listing) == [
        (AIProvider.ANTHROPIC, "Anthropic", "a2", AIBilling.SUBSCRIPTION, True),
        (AIProvider.OPENAI, "OpenAI", "o1", AIBilling.SUBSCRIPTION, False),
    ]
    assert resolve_provider_account("anthropic", root).account_id == "a2"


@_ROWS_CODE_CANNOT_CALL
def test_list_ai_providers_skips_an_account_code_cannot_call(
    tmp_path: Path,
    anthropic_snapshot_path: str,
    uncallable_row: tuple[str, str, str],
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts", [uncallable_row, _ANTHROPIC_ROW], default_account="x1"
    )

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert _listing_tuples(listing) == [
        (AIProvider.ANTHROPIC, "Anthropic", "a1", AIBilling.SUBSCRIPTION, True)
    ]


def test_list_ai_providers_skips_a_provider_whose_account_cannot_be_read(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [_OPENAI_ROW, _ANTHROPIC_ROW, _OPENROUTER_ROW],
        mru="o1",
    )

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert _listing_tuples(listing) == [
        (AIProvider.ANTHROPIC, "Anthropic", "a1", AIBilling.SUBSCRIPTION, False)
    ]


def test_list_ai_providers_skips_a_provider_whose_chosen_account_is_signed_out(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [_OPENAI_ROW, ("o2", "openai", "OpenAI"), _ANTHROPIC_ROW],
        mru="o2",
    )
    (root / "o2" / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai"})
    )

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert [row.provider for row in listing] == [AIProvider.ANTHROPIC]
    with pytest.raises(NoUsableAccountError, match="signed out"):
        read_ai_credential(
            resolve_provider_account("openai", root),
            anthropic_snapshot_path=anthropic_snapshot_path,
        )


def test_list_ai_providers_labels_the_api_key_lane_by_its_chosen_key_provider(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [_KEY_OPTION_ROW, _ANTHROPIC_KEY_OPTION_ROW],
        default_account="k1",
    )
    write_pi_key(root / "k2", "groq")
    write_pi_key(root / "k1", "anthropic")

    listing = list_ai_providers(root, anthropic_snapshot_path=anthropic_snapshot_path)

    assert _listing_tuples(listing) == [
        (AIProvider.API_KEY, "Anthropic", "k1", AIBilling.API_KEY, True)
    ]


def test_anthropic_key_in_the_account_settings_is_an_api_key_credential(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _account(tmp_path, AIProvider.ANTHROPIC)
    (account.account_dir / "settings.json").write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_API_KEY": "sk-ant-settings",
                    "ANTHROPIC_BASE_URL": "https://proxy/",
                }
            }
        )
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_API_KEY
    assert credential.billing is AIBilling.API_KEY
    assert (
        credential.api_key is not None
        and credential.api_key.get_secret_value() == "sk-ant-settings"
    )
    assert credential.api_base == "https://proxy"


def test_anthropic_snapshot_key_wins_over_a_signed_in_account(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _account(tmp_path, AIProvider.ANTHROPIC)
    (account.account_dir / "settings.json").write_text(
        json.dumps({"env": {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-token"}})
    )
    snapshot = Path(anthropic_snapshot_path)
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text("ANTHROPIC_API_KEY=sk-ant-pinned\n")

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_API_KEY
    assert (
        credential.api_key is not None
        and credential.api_key.get_secret_value() == "sk-ant-pinned"
    )
    assert credential.api_base is None


def test_anthropic_long_lived_token_is_a_subscription_sign_in(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _account(tmp_path, AIProvider.ANTHROPIC)
    (account.account_dir / "settings.json").write_text(
        json.dumps({"env": {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-token"}})
    )
    (account.account_dir / ".claude.json").write_text(
        json.dumps({"primaryApiKey": "sk-ant-stale"})
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_SIGN_IN
    assert credential.billing is AIBilling.SUBSCRIPTION
    assert credential.api_key is None


def test_anthropic_browser_sign_in_is_a_subscription_sign_in(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _account(tmp_path, AIProvider.ANTHROPIC)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_SIGN_IN
    assert credential.billing is AIBilling.SUBSCRIPTION


def test_anthropic_console_sign_in_bills_per_token(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _account(tmp_path, AIProvider.ANTHROPIC)
    (account.account_dir / ".claude.json").write_text(
        json.dumps({"primaryApiKey": "sk-ant-console"})
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_SIGN_IN
    assert credential.billing is AIBilling.API_KEY
    assert credential.api_key is None


def test_anthropic_credential_ignores_claude_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, anthropic_snapshot_path: str
) -> None:
    chat_account_dir = tmp_path / "chats-own-account"
    chat_account_dir.mkdir()
    (chat_account_dir / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-chat"}})
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(chat_account_dir))
    account = _account(tmp_path, AIProvider.ANTHROPIC)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_SIGN_IN


def test_anthropic_credential_ignores_credentials_in_the_process_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, anthropic_snapshot_path: str
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-the-chats-own")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://the-chats-proxy/")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-the-chats-own")
    account = _account(tmp_path, AIProvider.ANTHROPIC)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert credential.kind is AICredentialKind.ANTHROPIC_SIGN_IN
    assert credential.api_key is None


def test_openai_pasted_key_is_an_api_key_credential(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai"})
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.OPENAI_API_KEY
    assert credential.billing is AIBilling.API_KEY
    assert (
        credential.api_key is not None
        and credential.api_key.get_secret_value() == "sk-openai"
    )


def _openai_key_account(tmp_path: Path, config_text: str | None) -> AIAccount:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai"})
    )
    if config_text is not None:
        (account.account_dir / "config.toml").write_text(config_text)
    return account


def test_openai_key_is_sent_to_openai_when_the_account_names_no_endpoint(
    tmp_path: Path,
) -> None:
    account = _openai_key_account(tmp_path, 'cli_auth_credentials_store = "file"\n')

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.api_base is None


def test_openai_key_is_sent_to_the_endpoint_the_accounts_codex_config_names(
    tmp_path: Path,
) -> None:
    account = _openai_key_account(
        tmp_path,
        'cli_auth_credentials_store = "file"\n'
        'openai_base_url = "http://127.0.0.1:4000/v1/"\n',
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.OPENAI_API_KEY
    assert credential.api_base == "http://127.0.0.1:4000/v1"


@pytest.mark.parametrize(
    ("config_text", "problem"),
    [
        pytest.param("openai_base_url = \n", "cannot be read", id="not-toml"),
        pytest.param(
            'openai_base_url = "127.0.0.1:4000"\n',
            "not an http\\(s\\) URL",
            id="not-a-url",
        ),
    ],
)
def test_openai_key_account_whose_codex_config_is_unusable_raises_no_usable_account(
    tmp_path: Path, config_text: str, problem: str
) -> None:
    account = _openai_key_account(tmp_path, config_text)

    with pytest.raises(
        NoUsableAccountError,
        match=f"The OpenAI account Mine cannot be called: .*{problem}",
    ):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


@pytest.mark.parametrize(
    "config_text",
    [
        pytest.param('openai_base_url = "http://127.0.0.1:4000/v1"\n', id="names-one"),
        pytest.param("openai_base_url = \n", id="not-toml"),
    ],
)
def test_openai_sign_in_is_called_without_the_endpoint_its_codex_config_names(
    tmp_path: Path, config_text: str
) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "x"}})
    )
    (account.account_dir / "config.toml").write_text(config_text)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.OPENAI_SIGN_IN
    assert credential.api_base is None


def test_openai_key_without_a_mode_is_an_api_key_credential(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps({"OPENAI_API_KEY": "sk-openai"})
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.OPENAI_API_KEY


def test_openai_chatgpt_sign_in_is_a_subscription_sign_in(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "OPENAI_API_KEY": None,
                "tokens": {"access_token": "x"},
            }
        )
    )

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.OPENAI_SIGN_IN
    assert credential.billing is AIBilling.SUBSCRIPTION
    assert credential.api_key is None


def test_openai_api_key_mode_without_a_key_raises_no_usable_account(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": ""})
    )

    with pytest.raises(NoUsableAccountError, match="has no API key"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_openai_sign_in_of_another_codex_mode_raises_no_usable_account(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "bedrockApiKey", "OPENAI_API_KEY": None})
    )

    with pytest.raises(NoUsableAccountError, match="'bedrockApiKey' mode"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_an_unreadable_openai_key_file_raises_without_any_of_the_key(
    tmp_path: Path,
) -> None:
    secret_tail = "SECRETTAIL1234567890abcdef"
    account = _account(tmp_path, AIProvider.OPENAI)
    (account.account_dir / "auth.json").write_text(
        f'{{\n  "auth_mode": "apikey",\n  "OPENAI_API_KEY": "sk-proj-{secret_tail}'
    )

    with pytest.raises(NoUsableAccountError) as raised:
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )

    assert "not valid" in str(raised.value)
    assert "SECRET" not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__


def test_openai_account_without_auth_json_raises_no_usable_account(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.OPENAI)

    with pytest.raises(NoUsableAccountError, match="signed out"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_google_sign_in_is_a_subscription_credential(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.GOOGLE)
    write_agy_sign_in(account.account_dir)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.GOOGLE_SIGN_IN
    assert credential.billing is AIBilling.SUBSCRIPTION
    assert credential.api_key is None
    assert credential.pi_provider_id is None


def test_google_account_holding_a_gemini_api_key_is_an_api_key_credential(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.GOOGLE)
    write_agy_gemini_api_key(account.account_dir, "AIza-account-key-7302")

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.GOOGLE_API_KEY
    assert credential.billing is AIBilling.API_KEY
    assert credential.api_key is not None
    assert credential.api_key.get_secret_value() == "AIza-account-key-7302"
    assert credential.api_base is None
    assert credential.pi_provider_id is None


def test_google_account_whose_gemini_api_key_names_an_endpoint_carries_it_as_its_api_base(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.GOOGLE)
    write_agy_gemini_api_key(account.account_dir, "sk-proxy-key-7304")
    write_agy_gemini_base_url(account.account_dir, "http://127.0.0.1:4000")

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.GOOGLE_API_KEY
    assert credential.api_base == "http://127.0.0.1:4000"


def test_google_sign_in_outranks_a_gemini_api_key_in_the_same_account(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.GOOGLE)
    write_agy_gemini_api_key(account.account_dir, "AIza-account-key-7303")
    write_agy_sign_in(account.account_dir)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.GOOGLE_SIGN_IN
    assert credential.billing is AIBilling.SUBSCRIPTION
    assert credential.api_key is None


def test_grok_sign_in_is_a_subscription_credential(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.GROK)
    write_grok_sign_in(account.account_dir)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.GROK_SIGN_IN
    assert credential.billing is AIBilling.SUBSCRIPTION
    assert credential.api_key is None


def test_grok_account_without_its_sign_in_is_signed_out(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.GROK)
    (account.account_dir / "config.toml").write_text("[cli]\n")

    with pytest.raises(NoUsableAccountError, match="Grok account Mine is signed out"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_google_account_without_its_token_is_signed_out(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.GOOGLE)

    with pytest.raises(NoUsableAccountError, match="Gemini account Mine is signed out"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


@pytest.mark.parametrize(
    ("provider", "provider_id"),
    [
        (AIProvider.OPENROUTER, "openrouter"),
        (AIProvider.API_KEY, "groq"),
        (AIProvider.API_KEY, "anthropic"),
    ],
)
def test_pi_key_credential_names_its_provider_and_bills_per_token(
    provider: AIProvider, provider_id: str, tmp_path: Path
) -> None:
    account = _account(tmp_path, provider)
    write_pi_key(account.account_dir, provider_id)

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.kind is AICredentialKind.PI_KEY
    assert credential.pi_provider_id == provider_id
    assert credential.billing is AIBilling.API_KEY
    assert credential.api_key is None


def test_claude_subscription_token_added_as_an_anthropic_key_raises_without_the_token(
    tmp_path: Path,
) -> None:
    secret_tail = "SECRETTAIL0987654321fedcba"
    account = _account(tmp_path, AIProvider.API_KEY)
    (account.account_dir / "auth.json").write_text(
        json.dumps(
            {"anthropic": {"type": "api_key", "key": f"sk-ant-oat01-{secret_tail}"}}
        )
    )

    with pytest.raises(NoUsableAccountError) as raised:
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )

    assert "holds a Claude subscription token, not an API key" in str(raised.value)
    assert "Get a long-lived token" in str(raised.value)
    assert "SECRET" not in str(raised.value)


def test_opencode_go_key_bills_as_a_subscription(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.OPENCODE_GO)
    write_pi_key(account.account_dir, "opencode-go")

    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )

    assert credential.billing is AIBilling.SUBSCRIPTION
    assert credential.pi_provider_id == "opencode-go"


def test_pi_account_without_auth_json_is_signed_out(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.OPENROUTER)

    with pytest.raises(NoUsableAccountError, match="Mine is signed out"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_pi_auth_json_without_a_key_raises_no_usable_account(tmp_path: Path) -> None:
    account = _account(tmp_path, AIProvider.API_KEY)
    (account.account_dir / "auth.json").write_text(
        json.dumps(
            {
                "groq": {"type": "api_key", "key": ""},
                "openrouter": {"type": "oauth", "refresh": "r"},
            }
        )
    )

    with pytest.raises(NoUsableAccountError, match="has no API key"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_pi_auth_json_with_several_keys_raises_no_usable_account_naming_them(
    tmp_path: Path,
) -> None:
    account = _account(tmp_path, AIProvider.API_KEY)
    (account.account_dir / "auth.json").write_text(
        json.dumps(
            {
                "groq": {"type": "api_key", "key": "gsk-one"},
                "xai": {"type": "api_key", "key": "xai-two"},
            }
        )
    )

    with pytest.raises(NoUsableAccountError, match=r"several providers \(groq, xai\)"):
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )


def test_an_unreadable_pi_key_file_raises_without_any_of_the_key(
    tmp_path: Path,
) -> None:
    secret_tail = "SECRETTAIL0987654321fedcba"
    account = _account(tmp_path, AIProvider.API_KEY)
    (account.account_dir / "auth.json").write_text(
        f'{{"groq": {{"type": "api_key", "key": "gsk_{secret_tail}'
    )

    with pytest.raises(NoUsableAccountError) as raised:
        read_ai_credential(
            account, anthropic_snapshot_path=str(tmp_path / "unused.env")
        )

    assert "not valid" in str(raised.value)
    assert "SECRET" not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
