import json
from pathlib import Path

import pytest
from imbue.mngr_latchkey.github_app import GithubAppInstallationOutcome

from auth_sandbox.errors import SignInRequestError
from auth_sandbox.interfaces import FinishedCommand
from auth_sandbox.mock_latchkey_test import FakeClock, FakeLatchkey, FakeLatchkeyRunner
from auth_sandbox.sign_in import (
    SignInOutcome,
    SignInRequest,
    account_for_browser_sign_in,
    is_signed_in_through_github_app,
    offers_browser_sign_in,
    outcome_for_stored_accounts,
    parse_sign_in_request,
    read_outcome,
    run_sign_in,
    write_outcome,
)
from auth_sandbox.testing import (
    GITHUB_APP_LISTING,
    SLACK_LISTING,
    SLACK_SERVICE_INFO,
)

_REGISTRATION = {"origin": "https://api.example.com", "login": None}
# How long a sign-in in these tests has left once its browser has closed.
_SECONDS_LEFT = 240.0


def _request(**overrides: object) -> SignInRequest:
    fields: dict[str, object] = {
        "service": "slack",
        "account": None,
        "is_new_account": False,
        "registration": None,
    }
    fields.update(overrides)
    return SignInRequest.model_validate(fields)


def _runner(
    services_info: FinishedCommand | None = None,
    listing: str = json.dumps(SLACK_LISTING),
) -> FakeLatchkeyRunner:
    return FakeLatchkeyRunner(
        answer_by_subcommand={
            "services info": services_info
            or FinishedCommand(
                returncode=0, stdout=json.dumps(SLACK_SERVICE_INFO), stderr=""
            ),
            "auth list": FinishedCommand(returncode=0, stdout=listing, stderr=""),
        }
    )


def _run(
    request: SignInRequest,
    latchkey: FakeLatchkey,
    runner: FakeLatchkeyRunner,
    tmp_path: Path,
    seconds_left: float = _SECONDS_LEFT,
) -> SignInOutcome:
    clock = FakeClock()
    return run_sign_in(
        request,
        latchkey,
        runner,
        "/opt/latchkey",
        {"LATCHKEY_DIRECTORY": str(tmp_path)},
        tmp_path / "browser_state.json.enc",
        clock,
        clock.now() + seconds_left,
    )


def test_a_sign_in_describes_the_service_signs_in_and_names_the_one_account_stored(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    runner = _runner()
    (tmp_path / "browser_state.json.enc").write_bytes(b"machine session")

    outcome = _run(_request(account="picked@example.com"), latchkey, runner, tmp_path)

    assert outcome == SignInOutcome(
        is_signed_in=True, account="me@example.com", detail=None
    )
    assert latchkey.initialized_count == 1
    assert latchkey.registrations == []
    # Slack tells who logged in, so the picked account is not named to latchkey.
    assert latchkey.browser_calls == [("slack", None)]
    assert [run.argv for run in runner.runs] == [
        ("/opt/latchkey", "services", "info", "slack", "--offline"),
        ("/opt/latchkey", "auth", "list", "--offline"),
    ]
    assert all(
        run.environment == {"LATCHKEY_DIRECTORY": str(tmp_path)} for run in runner.runs
    )
    assert (tmp_path / "browser_state.json.enc").read_bytes() == b"machine session"
    # Slack is not signed in to through the GitHub app, so nothing is waited for and nothing removed.
    assert latchkey.installation_waits == []
    assert latchkey.cleared_accounts == []


def test_a_new_accounts_sign_in_removes_the_browser_state_before_the_browser_starts(
    tmp_path: Path,
) -> None:
    state = tmp_path / "browser_state.json.enc"
    state.write_bytes(b"machine session")
    seen: list[bool] = []
    latchkey = FakeLatchkey(on_auth_browser=lambda: seen.append(state.exists()))

    outcome = _run(_request(is_new_account=True), latchkey, _runner(), tmp_path)

    assert outcome.is_signed_in is True
    assert seen == [False]


def test_a_registration_is_written_after_the_config_merge_and_before_the_service_is_described(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    runner = _runner(listing=json.dumps({"custom_https_api_example_com": {"": {}}}))

    outcome = _run(
        _request(service="custom_https_api_example_com", registration=_REGISTRATION),
        latchkey,
        runner,
        tmp_path,
    )

    assert outcome == SignInOutcome(is_signed_in=True, account="", detail=None)
    assert latchkey.registrations == [("custom_https_api_example_com", _REGISTRATION)]
    assert latchkey.initialized_count == 1


def test_a_refused_registration_fails_the_sign_in_with_its_reason_and_asks_latchkey_nothing_more(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey(registration_refusal="its origin is not the machine's")
    runner = _runner()

    outcome = _run(_request(registration=_REGISTRATION), latchkey, runner, tmp_path)

    assert outcome == SignInOutcome(
        is_signed_in=False, account=None, detail="its origin is not the machine's"
    )
    assert latchkey.browser_calls == []
    assert runner.runs == []


def test_a_service_that_takes_typed_credentials_is_a_failed_sign_in_and_launches_nothing(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    state = tmp_path / "browser_state.json.enc"
    state.write_bytes(b"machine session")
    runner = _runner(
        services_info=FinishedCommand(
            returncode=0, stdout=json.dumps({"authOptions": ["set"]}), stderr=""
        )
    )

    outcome = _run(
        _request(service="aws", is_new_account=True), latchkey, runner, tmp_path
    )

    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert "aws takes typed credentials" in outcome.detail
    assert latchkey.browser_calls == []
    assert state.exists()


def test_a_service_latchkey_cannot_describe_signs_in_through_the_browser(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    runner = _runner(
        services_info=FinishedCommand(
            returncode=1, stdout="", stderr="Error: Failed to decrypt."
        )
    )

    outcome = _run(_request(), latchkey, runner, tmp_path)

    assert outcome.is_signed_in is True
    assert latchkey.browser_calls == [("slack", None)]


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("Login cancelled by the user", "Login cancelled by the user"),
        ("", "latchkey stored no credential"),
    ],
)
def test_a_credential_latchkey_did_not_store_fails_the_sign_in_with_its_reason(
    tmp_path: Path, detail: str, expected: str
) -> None:
    latchkey = FakeLatchkey(is_sign_in_stored=False, sign_in_detail=detail)
    runner = _runner()

    outcome = _run(_request(), latchkey, runner, tmp_path)

    assert outcome == SignInOutcome(is_signed_in=False, account=None, detail=expected)
    # Nothing was stored, so the store is not listed.
    assert [run.argv[1:3] for run in runner.runs] == [("services", "info")]


def test_a_failed_listing_after_a_stored_credential_fails_the_sign_in_with_its_reason(
    tmp_path: Path,
) -> None:
    outcome = _run(_request(), FakeLatchkey(), _runner(listing="not json"), tmp_path)
    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert "listing the stored accounts printed no JSON" in outcome.detail


@pytest.mark.parametrize(
    "installation",
    [
        GithubAppInstallationOutcome.INSTALLED,
        # GitHub did not say what the account's installations are: the sign-in itself went through.
        GithubAppInstallationOutcome.NOT_CHECKED,
    ],
)
def test_a_github_account_of_the_apps_tokens_is_held_until_its_app_is_installed(
    tmp_path: Path, installation: GithubAppInstallationOutcome
) -> None:
    latchkey = FakeLatchkey(installation_outcome=installation)

    outcome = _run(
        _request(service="github"),
        latchkey,
        _runner(listing=json.dumps(GITHUB_APP_LISTING)),
        tmp_path,
    )

    assert outcome == SignInOutcome(is_signed_in=True, account="octocat", detail=None)
    # The wait is given what is left of the sign-in's time.
    assert latchkey.installation_waits == [("octocat", _SECONDS_LEFT)]
    assert latchkey.cleared_accounts == []


def test_a_github_account_whose_app_is_not_installed_in_time_fails_the_sign_in_and_is_removed(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey(
        installation_outcome=GithubAppInstallationOutcome.NOT_INSTALLED
    )

    outcome = _run(
        _request(service="github"),
        latchkey,
        _runner(listing=json.dumps(GITHUB_APP_LISTING)),
        tmp_path,
    )

    assert outcome == SignInOutcome(
        is_signed_in=False,
        account=None,
        detail=(
            "The Imbue Studio GitHub app was not installed for 'octocat' in time. Install it at"
            " https://github.com/apps/imbue-studio and sign in again."
        ),
    )
    # A later sign-in in the same sandbox has to find a store with no account of the service.
    assert latchkey.cleared_accounts == [("github", "octocat")]


def test_a_github_sign_in_that_is_ended_while_it_waits_for_its_app_removes_the_account(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey(installation_outcome=GithubAppInstallationOutcome.CANCELLED)

    outcome = _run(
        _request(service="github"),
        latchkey,
        _runner(listing=json.dumps(GITHUB_APP_LISTING)),
        tmp_path,
    )

    assert outcome == SignInOutcome(
        is_signed_in=False,
        account=None,
        detail="The sign-in was ended before the Imbue Studio GitHub app was installed.",
    )
    assert latchkey.cleared_accounts == [("github", "octocat")]


def test_an_account_that_cannot_be_removed_still_fails_the_sign_in_and_is_logged(
    tmp_path: Path, logged_messages: list[str]
) -> None:
    latchkey = FakeLatchkey(
        installation_outcome=GithubAppInstallationOutcome.NOT_INSTALLED,
        clear_refusal="Error: the store is locked",
    )

    outcome = _run(
        _request(service="github"),
        latchkey,
        _runner(listing=json.dumps(GITHUB_APP_LISTING)),
        tmp_path,
    )

    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert "was not installed for 'octocat' in time" in outcome.detail
    assert any(
        "'octocat' of github could not be removed: Error: the store is locked"
        in message
        for message in logged_messages
    )


def test_a_sign_in_whose_time_is_already_up_waits_for_the_github_app_no_time_at_all(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()

    _run(
        _request(service="github"),
        latchkey,
        _runner(listing=json.dumps(GITHUB_APP_LISTING)),
        tmp_path,
        seconds_left=-90.0,
    )

    assert latchkey.installation_waits == [("octocat", 0.0)]


@pytest.mark.parametrize(
    ("service", "listing"),
    [
        # A GitHub account that holds a token latchkey created has no installations to wait on.
        ("github", {"github": {"octocat": {"credentialType": "githubTokenBasicAuth"}}}),
        # Another service's OAuth account is not the GitHub app's.
        ("linear", {"linear": {"me@example.com": {"credentialType": "oauth"}}}),
    ],
)
def test_only_a_github_account_of_the_apps_tokens_is_waited_for(
    tmp_path: Path, service: str, listing: dict[str, object]
) -> None:
    latchkey = FakeLatchkey(
        installation_outcome=GithubAppInstallationOutcome.NOT_INSTALLED
    )

    outcome = _run(
        _request(service=service),
        latchkey,
        _runner(listing=json.dumps(listing)),
        tmp_path,
    )

    assert outcome.is_signed_in is True
    assert latchkey.installation_waits == []
    assert latchkey.cleared_accounts == []


def test_a_store_that_holds_two_github_accounts_fails_the_sign_in_without_waiting_for_the_app(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    listing = {
        "github": {
            "octocat": {"credentialType": "oauth"},
            "hubot": {"credentialType": "oauth"},
        }
    }

    outcome = _run(
        _request(service="github"),
        latchkey,
        _runner(listing=json.dumps(listing)),
        tmp_path,
    )

    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert "holds 2 accounts of github" in outcome.detail
    assert latchkey.installation_waits == []


def test_only_a_github_account_whose_credential_is_the_apps_is_signed_in_through_it() -> (
    None
):
    assert (
        is_signed_in_through_github_app("github", {"credentialType": "oauth"}) is True
    )
    assert (
        is_signed_in_through_github_app(
            "github", {"credentialType": "githubTokenBasicAuth"}
        )
        is False
    )
    assert is_signed_in_through_github_app("github", {}) is False
    assert is_signed_in_through_github_app("github", None) is False
    assert (
        is_signed_in_through_github_app("gitlab", {"credentialType": "oauth"}) is False
    )


def test_only_exactly_one_stored_account_of_the_service_is_a_sign_in() -> None:
    assert outcome_for_stored_accounts("slack", {"a@example.com": {}}) == SignInOutcome(
        is_signed_in=True, account="a@example.com", detail=None
    )
    for accounts in ({}, {"a@example.com": {}, "b@example.com": {}}):
        outcome = outcome_for_stored_accounts("slack", accounts)
        assert outcome.is_signed_in is False
        assert outcome.account is None
        assert outcome.detail is not None
        assert f"holds {len(accounts)} accounts of slack" in outcome.detail


def test_only_a_service_that_lists_its_options_without_the_browser_takes_typed_credentials() -> (
    None
):
    assert offers_browser_sign_in({"authOptions": ["browser", "set"]}) is True
    assert offers_browser_sign_in({"authOptions": ["set"]}) is False
    # A service latchkey does not know, or one described without options, signs in through the browser as on
    # the desktop.
    assert offers_browser_sign_in({}) is True
    assert offers_browser_sign_in({"authOptions": []}) is True
    assert offers_browser_sign_in({"authOptions": "set"}) is True


def test_only_a_service_that_cannot_detect_the_login_account_is_named_one() -> None:
    assert (
        account_for_browser_sign_in(
            {"capabilities": {"detectsLoginAccount": False}}, "work"
        )
        == "work"
    )
    assert (
        account_for_browser_sign_in(
            {"capabilities": {"detectsLoginAccount": True}}, "work"
        )
        is None
    )
    assert account_for_browser_sign_in({}, "work") is None
    assert (
        account_for_browser_sign_in(
            {"capabilities": {"detectsLoginAccount": False}}, None
        )
        is None
    )


def test_parse_sign_in_request_reads_every_field_and_ignores_unknown_ones() -> None:
    assert parse_sign_in_request(
        {
            "service": "custom_https_api_example_com",
            "account": "work",
            "is_new_account": True,
            "registration": _REGISTRATION,
            "later": 1,
        }
    ) == SignInRequest(
        service="custom_https_api_example_com",
        account="work",
        is_new_account=True,
        registration=_REGISTRATION,
    )
    assert (
        parse_sign_in_request({"service": "slack", "is_new_account": False})
        == _request()
    )


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ({"is_new_account": False}, "'service' must be a service's name"),
        ({"service": "", "is_new_account": False}, "'service' must be"),
        ({"service": "Slack", "is_new_account": False}, "'service' must be"),
        ({"service": "-x", "is_new_account": False}, "'service' must be"),
        ({"service": "a b", "is_new_account": False}, "'service' must be"),
        ({"service": "s" * 301, "is_new_account": False}, "'service' must be"),
        (
            {"service": "slack", "account": "", "is_new_account": False},
            "'account' must be",
        ),
        (
            {"service": "slack", "account": "a\nb", "is_new_account": False},
            "'account' must be",
        ),
        (
            {"service": "slack", "account": "-a", "is_new_account": False},
            "'account' must be",
        ),
        ({"service": "slack"}, "'is_new_account' must be true or false"),
        ({"service": "slack", "is_new_account": 1}, "'is_new_account' must be"),
        (
            {"service": "slack", "is_new_account": False, "registration": "x"},
            "'registration' must be an object or null",
        ),
    ],
)
def test_parse_sign_in_request_refuses_a_malformed_request(
    document: dict[str, object], reason: str
) -> None:
    with pytest.raises(SignInRequestError, match=reason):
        parse_sign_in_request(document)


def test_an_outcome_is_read_back_as_written_and_a_missing_or_malformed_one_is_none(
    tmp_path: Path,
) -> None:
    path = tmp_path / "outcome.json"
    assert read_outcome(path) is None

    outcome = SignInOutcome(is_signed_in=True, account="me@example.com", detail=None)
    write_outcome(path, outcome)
    assert read_outcome(path) == outcome

    path.write_text('{"is_signed_in": "perhaps"}')
    assert read_outcome(path) is None
