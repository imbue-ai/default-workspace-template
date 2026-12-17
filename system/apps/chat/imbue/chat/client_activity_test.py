from ai_integration.account_types import ACCOUNT_TYPES
from workspace_layout.primitives import FirstChatSuggestionId
from workspace_layout.primitives import ProviderCredentialKind
from workspace_layout.primitives import ProviderLane
from workspace_layout.testing import FakeShell

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import index_path
from imbue.chat.accounts import mint_account_dir
from imbue.chat.client_activity import provider_lane
from imbue.chat.client_activity import report_first_chat_suggestion
from imbue.chat.client_activity import report_provider_connected
from imbue.chat.client_activity import report_provider_disconnected
from imbue.chat.client_activity import report_provider_step
from imbue.chat.client_activity import reported_client_id
from imbue.chat.testing import wait_until_true


def _reports(shell: FakeShell, count: int) -> list[dict[str, object]]:
    """The provider reports the shell was sent, once ``count`` have arrived (each goes out on its own thread)."""
    wait_until_true(lambda: len(shell.provider_activities) >= count, 5.0, f"{count} provider reports")
    return [report.model_dump(mode="json") for report in shell.provider_activities]


def _connect_account(lane: str) -> None:
    account_id, _ = mint_account_dir()
    commit_account(account_id, lane, lane)


def test_the_shells_log_has_a_word_for_every_lane_an_account_can_be_on_and_no_other() -> None:
    assert {lane.value for lane in ProviderLane} == {account_type.id for account_type in ACCOUNT_TYPES}
    assert provider_lane("opencode-go") is ProviderLane.OPENCODE_GO
    assert provider_lane("somebody@example.com") is None


def test_a_sign_in_and_a_removal_are_reported_by_lane_and_count() -> None:
    shell = FakeShell()
    _connect_account("anthropic")

    report_provider_connected(
        shell, "anthropic", is_new_account=True, account_seq=1, credential_kind=ProviderCredentialKind.SUBSCRIPTION
    )
    assert _reports(shell, 1) == [
        {
            "kind": "provider_connected",
            "client_id": None,
            "lane": "anthropic",
            "is_new_account": True,
            "account_count": 1,
            "account_seq": 1,
            "credential_kind": "subscription",
        }
    ]
    report_provider_disconnected(shell, "anthropic", account_seq=1, credential_kind=ProviderCredentialKind.UNKNOWN)
    assert _reports(shell, 2)[1] == {
        "kind": "provider_disconnected",
        "client_id": None,
        "lane": "anthropic",
        "is_new_account": False,
        "account_count": 1,
        "account_seq": 1,
        "credential_kind": "unknown",
    }


def test_a_lane_the_shells_log_does_not_list_is_not_reported() -> None:
    shell = FakeShell()

    report_provider_connected(shell, "a-lane-from-a-newer-build", True, 1, ProviderCredentialKind.API_KEY)
    report_provider_disconnected(shell, "a-lane-from-a-newer-build", 1, ProviderCredentialKind.API_KEY)
    # A report that is sent arrives after the two that were not.
    report_provider_step(shell, is_done=False, client_id="client-1")

    assert [report["kind"] for report in _reports(shell, 1)] == ["provider_step_shown"]


def test_the_provider_page_is_reported_for_the_client_it_named_and_for_none_when_the_name_is_unusable() -> None:
    assert reported_client_id("client-1") == "client-1"
    assert reported_client_id("") is None
    assert reported_client_id("../c1") is None
    shell = FakeShell()
    _connect_account("anthropic")
    _connect_account("openai")

    report_provider_step(shell, is_done=True, client_id="not an id")

    assert _reports(shell, 1) == [
        {
            "kind": "provider_step_done",
            "client_id": None,
            "lane": None,
            "is_new_account": False,
            "account_count": 2,
            "account_seq": 0,
            "credential_kind": "unknown",
        }
    ]


def test_an_account_index_that_cannot_be_read_skips_the_report_and_raises_nothing() -> None:
    shell = FakeShell()
    index_path().parent.mkdir(parents=True, exist_ok=True)
    index_path().write_text("not an index", encoding="utf-8")

    report_provider_connected(shell, "anthropic", True, 1, ProviderCredentialKind.API_KEY)
    report_provider_disconnected(shell, "anthropic", 1, ProviderCredentialKind.API_KEY)
    report_provider_step(shell, is_done=True, client_id="client-1")
    # A report that is sent arrives after the three that were not.
    index_path().unlink()
    report_provider_step(shell, is_done=False, client_id="client-1")

    assert [report["kind"] for report in _reports(shell, 1)] == ["provider_step_shown"]


def test_a_first_chat_pick_is_reported_by_its_id_with_the_client_when_it_is_usable() -> None:
    shell = FakeShell()

    report_first_chat_suggestion(shell, FirstChatSuggestionId("start-showcase"), "client-1", is_owner=True)
    wait_until_true(lambda: len(shell.first_chat_suggestions) == 1, 5.0, "the first report")
    report_first_chat_suggestion(shell, FirstChatSuggestionId("idea-2"), "", is_owner=False)
    wait_until_true(lambda: len(shell.first_chat_suggestions) == 2, 5.0, "the second report")

    assert [report.model_dump(mode="json") for report in shell.first_chat_suggestions] == [
        {"suggestion_id": "start-showcase", "client_id": "client-1", "is_owner": True},
        {"suggestion_id": "idea-2", "client_id": None, "is_owner": False},
    ]
