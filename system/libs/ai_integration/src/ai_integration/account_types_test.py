from ai_integration.account_calls import DEFAULT_PI_MODELS
from ai_integration.account_types import ACCOUNT_TYPES, HARNESS_LABELS
from ai_integration.ai_accounts import SUPPORTED_PROVIDER_BY_LANE
from ai_integration.data_types import AIProvider
from ai_integration.harnesses.pi_coding.runner import _CREDENTIAL_ENVIRONMENT_VARIABLES

_KEY_PROVIDERS = [
    key_provider
    for account_type in ACCOUNT_TYPES
    for key_provider in account_type.key_providers
]


def test_account_type_ids_are_unique() -> None:
    ids = [account_type.id for account_type in ACCOUNT_TYPES]

    assert len(ids) == len(set(ids))


def test_every_harness_an_account_type_runs_on_has_a_label() -> None:
    """The label is the "(Claude Code)" half of every account's label; a missing one would leave an account nobody can attribute."""
    assert [
        account_type.id
        for account_type in ACCOUNT_TYPES
        if account_type.harness not in HARNESS_LABELS
    ] == []


def test_only_the_account_types_on_pi_offer_key_providers() -> None:
    assert {
        account_type.id: account_type.harness
        for account_type in ACCOUNT_TYPES
        if account_type.key_providers
    } == {
        "opencode-go": "pi-coding",
        "openrouter": "pi-coding",
        "api-key": "pi-coding",
    }


def test_key_provider_ids_are_unique_within_an_account_type() -> None:
    for account_type in ACCOUNT_TYPES:
        ids = [key.provider_id for key in account_type.key_providers]
        assert len(ids) == len(set(ids)), account_type.id


def test_every_ai_provider_is_an_account_type_and_grok_is_the_only_one_code_cannot_call() -> (
    None
):
    assert {account_type.id for account_type in ACCOUNT_TYPES} - {
        provider.value for provider in AIProvider
    } == {"grok"}
    assert SUPPORTED_PROVIDER_BY_LANE == {
        provider.value: provider for provider in AIProvider
    }
    assert set(SUPPORTED_PROVIDER_BY_LANE) <= {
        account_type.id for account_type in ACCOUNT_TYPES
    }


def test_every_key_provider_has_a_default_pi_model() -> None:
    assert set(DEFAULT_PI_MODELS) == {key.provider_id for key in _KEY_PROVIDERS}


def test_pi_runs_without_the_ambient_key_of_any_key_provider() -> None:
    assert (
        sorted(
            {key.env_var for key in _KEY_PROVIDERS} - _CREDENTIAL_ENVIRONMENT_VARIABLES
        )
        == []
    )
