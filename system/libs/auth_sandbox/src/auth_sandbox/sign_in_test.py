import json
from pathlib import Path

import pytest
from imbue.mngr_latchkey.core import SignInMethod

from auth_sandbox.errors import MissingMaterialError, SignInRequestError
from auth_sandbox.interfaces import FinishedCommand
from auth_sandbox.mock_latchkey_test import FakeLatchkey, FakeLatchkeyRunner
from auth_sandbox.sign_in import (
    SignInBrowser,
    SignInOutcome,
    SignInRequest,
    account_for_browser_sign_in,
    offered_sign_in_browsers,
    offers_browser_sign_in,
    outcome_for_stored_accounts,
    parse_sign_in_request,
    read_outcome,
    run_sign_in,
    write_outcome,
)
from auth_sandbox.testing import CALLBACK_PAYLOAD, SLACK_LISTING, SLACK_SERVICE_INFO

_REGISTRATION = {"origin": "https://api.example.com", "login": None}
_GITHUB_LISTING = json.dumps({"github": {"octocat": {"credentialType": "oauth"}}})
_SANDBOX_ALONE = offered_sign_in_browsers(None)
_BOTH_BROWSERS = offered_sign_in_browsers(CALLBACK_PAYLOAD)


def _request(**overrides: object) -> SignInRequest:
    fields: dict[str, object] = {
        "service": "slack",
        "account": None,
        "is_new_account": False,
        "registration": None,
        "method": None,
        "browser": SignInBrowser.SANDBOX,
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
    callback_payload: str | None = None,
) -> SignInOutcome:
    return run_sign_in(
        request,
        latchkey,
        runner,
        "/opt/latchkey",
        {"LATCHKEY_DIRECTORY": str(tmp_path)},
        tmp_path / "browser_state.json.enc",
        callback_payload,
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


def test_a_sign_in_by_a_method_runs_the_method_and_names_the_account_stored(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    runner = _runner(listing=_GITHUB_LISTING)

    outcome = _run(_request(service="github", method="APP"), latchkey, runner, tmp_path)

    assert outcome == SignInOutcome(is_signed_in=True, account="octocat", detail=None)
    assert latchkey.method_calls == [("github", SignInMethod.APP)]
    # Never the service's own sign-in, which creates a token.
    assert latchkey.browser_calls == []


def test_a_sign_in_that_names_no_method_is_the_services_own(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()

    _run(
        _request(service="github"), latchkey, _runner(listing=_GITHUB_LISTING), tmp_path
    )

    assert latchkey.method_calls == []
    assert latchkey.browser_calls == [("github", None)]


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


def test_a_sign_in_in_the_owners_own_browser_hands_latchkey_the_payload_and_removes_no_browser_state(
    tmp_path: Path,
) -> None:
    state = tmp_path / "browser_state.json.enc"
    state.write_bytes(b"machine session")
    seen: list[bool] = []
    latchkey = FakeLatchkey(on_auth_browser=lambda: seen.append(state.exists()))

    outcome = _run(
        _request(browser=SignInBrowser.OWN, is_new_account=True),
        latchkey,
        _runner(),
        tmp_path,
        CALLBACK_PAYLOAD,
    )

    assert outcome == SignInOutcome(
        is_signed_in=True, account="me@example.com", detail=None
    )
    assert latchkey.own_browser_calls == [("slack", CALLBACK_PAYLOAD, None)]
    # Never the sign-in that opens the sandbox's browser.
    assert latchkey.browser_calls == []
    assert latchkey.method_calls == []
    assert seen == [True]


def test_a_sign_in_in_the_owners_own_browser_names_the_account_by_the_rule_of_every_sign_in(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()
    runner = _runner(
        services_info=FinishedCommand(
            returncode=0,
            stdout=json.dumps({"capabilities": {"detectsLoginAccount": False}}),
            stderr="",
        ),
        listing=json.dumps({"fastmail": {"work": {"credentialType": "oauth"}}}),
    )

    outcome = _run(
        _request(service="fastmail", account="work", browser=SignInBrowser.OWN),
        latchkey,
        runner,
        tmp_path,
        CALLBACK_PAYLOAD,
    )

    assert outcome == SignInOutcome(is_signed_in=True, account="work", detail=None)
    assert latchkey.own_browser_calls == [("fastmail", CALLBACK_PAYLOAD, "work")]


def test_a_sign_in_in_the_owners_own_browser_cannot_run_in_a_sandbox_created_with_no_payload(
    tmp_path: Path,
) -> None:
    latchkey = FakeLatchkey()

    with pytest.raises(MissingMaterialError, match="no payload"):
        _run(_request(browser=SignInBrowser.OWN), latchkey, _runner(), tmp_path)

    assert latchkey.own_browser_calls == []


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
        },
        _SANDBOX_ALONE,
    ) == SignInRequest(
        service="custom_https_api_example_com",
        account="work",
        is_new_account=True,
        registration=_REGISTRATION,
        method=None,
        browser=SignInBrowser.SANDBOX,
    )
    assert parse_sign_in_request(
        {"service": "github", "is_new_account": False, "method": "APP"},
        _SANDBOX_ALONE,
    ) == _request(service="github", method="APP")
    assert (
        parse_sign_in_request(
            {"service": "slack", "is_new_account": False}, _SANDBOX_ALONE
        )
        == _request()
    )


def test_a_sandbox_offers_the_owners_own_browser_only_when_it_was_created_with_a_payload() -> (
    None
):
    assert offered_sign_in_browsers(None) == (SignInBrowser.SANDBOX,)
    assert offered_sign_in_browsers(CALLBACK_PAYLOAD) == (
        SignInBrowser.SANDBOX,
        SignInBrowser.OWN,
    )


@pytest.mark.parametrize(
    ("named", "expected"),
    [
        ("OWN", SignInBrowser.OWN),
        ("SANDBOX", SignInBrowser.SANDBOX),
        (None, SignInBrowser.SANDBOX),
    ],
)
def test_parse_sign_in_request_reads_the_browser_and_takes_none_as_the_sandboxs(
    named: str | None, expected: SignInBrowser
) -> None:
    document = {"service": "slack", "is_new_account": False, "browser": named}
    assert parse_sign_in_request(document, _BOTH_BROWSERS) == _request(browser=expected)


def test_parse_sign_in_request_refuses_the_owners_own_browser_where_the_sandbox_does_not_offer_it() -> (
    None
):
    document = {"service": "slack", "is_new_account": False, "browser": "OWN"}
    with pytest.raises(
        SignInRequestError,
        match="'browser' must be one of the sign-in browsers this sandbox offers",
    ):
        parse_sign_in_request(document, _SANDBOX_ALONE)
    # The sandbox's own browser is every sandbox's.
    assert (
        parse_sign_in_request({**document, "browser": "SANDBOX"}, _SANDBOX_ALONE)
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
        (
            {"service": "github", "is_new_account": False, "method": True},
            "'method' must be a sign-in method of the service or null",
        ),
        (
            {"service": "github", "is_new_account": False, "method": "MAGIC"},
            "'method' must be a sign-in method of the service or null",
        ),
        (
            {"service": "slack", "is_new_account": False, "method": "APP"},
            "'method' must be a sign-in method of the service or null",
        ),
        (
            {"service": "slack", "is_new_account": False, "browser": 7},
            "'browser' must be SANDBOX or OWN",
        ),
        (
            {"service": "slack", "is_new_account": False, "browser": "own"},
            "'browser' must be SANDBOX or OWN",
        ),
        (
            {
                "service": "github",
                "is_new_account": False,
                "method": "APP",
                "browser": "OWN",
            },
            "'browser' must be SANDBOX for a sign-in by a method",
        ),
    ],
)
def test_parse_sign_in_request_refuses_a_malformed_request(
    document: dict[str, object], reason: str
) -> None:
    with pytest.raises(SignInRequestError, match=reason):
        parse_sign_in_request(document, _BOTH_BROWSERS)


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
