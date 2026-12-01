import base64
import hashlib
import json
import logging
import os
import stat

import httpx2
import pytest
from flask import Flask
from flask.testing import FlaskClient
from imbue.mngr_latchkey.github_app import GithubAppInstallationOutcome
from werkzeug.test import TestResponse

from auth_sandbox.errors import ServiceConfigurationError
from auth_sandbox.mock_latchkey_test import FakeScreenProbe
from auth_sandbox.mock_sign_in_program_test import (
    CRASH_EXIT_CODE,
    FakeSignInPlan,
    read_record,
)
from auth_sandbox.primitives import CHROME_ORIGIN_ENV_VAR
from auth_sandbox.runtime_files import SandboxPaths
from auth_sandbox.screen_probe import HttpScreenProbe
from auth_sandbox.service import (
    SESSION_BODY_LIMIT_BYTES,
    chrome_origin_from_environ,
    is_control_token,
)
from auth_sandbox.serving import serve_in_background
from auth_sandbox.session import SessionSettings, read_session_settings
from auth_sandbox.sign_in import SignInRequest
from auth_sandbox.sign_in_program import SIGN_IN_ENDING_SECONDS, SIGN_IN_SESSION_SECONDS
from auth_sandbox.sign_in_session import SandboxSession, SignInState
from auth_sandbox.testing import (
    CHROME_ORIGIN,
    CONTROL_TOKEN,
    GITHUB_APP_LISTING,
    LATCHKEY_KEY,
    SLACK_LISTING,
    FakeSignInFiles,
    bearer,
    claim,
    is_process_gone,
    put_session,
    session_body,
    sign_in_body,
    wait_for_sign_in_to_end,
)

_TOKEN_ROUTES = (
    ("PUT", "/session"),
    ("POST", "/sign-in"),
    ("GET", "/sign-in"),
    ("POST", "/sign-in/cancel"),
    ("GET", "/result"),
    ("GET", "/browser-state"),
)
_STATE = b"\x00the machine's browser state, under K"
_STORE = "the store the sign-in wrote, under K"
_FORMAT_STAMP = "the store's format stamp"
_STATE_AFTER = "the browser state the sign-in left, under K"


def _plan(files: FakeSignInFiles, **overrides: object) -> FakeSignInPlan:
    """A sign-in whose browser stays open until the test closes it, and which then stores one slack account."""
    fields: dict[str, object] = {
        "record_path": files.record_path,
        "release_path": files.release_path,
        "listing": SLACK_LISTING,
        "store_files": {
            "credentials.json.enc": _STORE,
            "data-format-version": _FORMAT_STAMP,
            "browser_state.json.enc": _STATE_AFTER,
        },
    }
    fields.update(overrides)
    return FakeSignInPlan.model_validate(fields)


def _github_plan(files: FakeSignInFiles, **overrides: object) -> FakeSignInPlan:
    """A sign-in to GitHub whose browser closes at once, having authorized the GitHub app as one account, and
    which then waits for that app's installation until the test ends the wait."""
    fields: dict[str, object] = {
        "release_path": None,
        "listing": GITHUB_APP_LISTING,
        "installation_record_path": files.installation_record_path,
        "installation_release_path": files.installation_release_path,
    }
    fields.update(overrides)
    return _plan(files, **fields)


def _start(client: FlaskClient, **overrides: object) -> None:
    response = client.post(
        "/sign-in", json=sign_in_body(**overrides), headers=bearer(CONTROL_TOKEN)
    )
    assert response.status_code == 202, response.get_data(as_text=True)
    assert response.get_json() == {}


def _status(client: FlaskClient) -> dict[str, object]:
    response = client.get("/sign-in", headers=bearer(CONTROL_TOKEN))
    assert response.status_code == 200
    return response.get_json()


def _sign_in_to_the_end(
    client: FlaskClient,
    session: SandboxSession,
    files: FakeSignInFiles,
    plan: FakeSignInPlan,
    **overrides: object,
) -> SignInState:
    files.plan(plan)
    _start(client, **overrides)
    if plan.release_path is not None:
        files.wait_for_the_browser()
        files.close_the_browser()
    return wait_for_sign_in_to_end(session)


def _refusal_code(response: TestResponse) -> tuple[int, str]:
    body = response.get_json()
    assert set(body) == {"code", "error", "detail"}
    return response.status_code, body["code"]


def test_health_answers_anyone_even_in_a_sandbox_nobody_has_claimed(
    unclaimed_client: FlaskClient,
) -> None:
    response = unclaimed_client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {}


def test_health_is_unavailable_until_the_screen_answers_too(
    unclaimed_client: FlaskClient, screen_probe: FakeScreenProbe
) -> None:
    screen_probe.is_up = False
    down = unclaimed_client.get("/health", headers={"Origin": CHROME_ORIGIN})
    assert down.status_code == 503
    assert down.get_json() == {}
    # A tab reads this through the tunnel, so the answer is the web client's to read either way.
    assert down.headers["Access-Control-Allow-Origin"] == CHROME_ORIGIN

    screen_probe.is_up = True
    up = unclaimed_client.get("/health", headers={"Origin": CHROME_ORIGIN})
    assert up.status_code == 200
    assert up.get_json() == {}
    assert up.headers["Access-Control-Allow-Origin"] == CHROME_ORIGIN


def test_the_screen_is_asked_over_http_and_anything_but_its_200_is_down() -> None:
    screen = Flask("fake-screen")
    answers = {"status": 200}

    @screen.get("/health")
    def health() -> tuple[dict[str, str], int]:
        return {"lifecycle": "running", "status": "ok"}, answers["status"]

    with serve_in_background("127.0.0.1", 0, screen) as server:
        probe = HttpScreenProbe(health_url=f"http://127.0.0.1:{server.port}/health")
        assert probe.is_healthy() is True
        answers["status"] = 401
        assert probe.is_healthy() is False
    # Nothing listens there any more.
    assert probe.is_healthy() is False


@pytest.mark.parametrize(("method", "route"), _TOKEN_ROUTES)
def test_every_other_route_needs_the_control_token(
    client: FlaskClient, method: str, route: str
) -> None:
    without = client.open(route, method=method)
    assert _refusal_code(without) == (401, "UNAUTHORIZED")
    with_another = client.open(route, method=method, headers=bearer("another-token"))
    assert _refusal_code(with_another) == (401, "UNAUTHORIZED")
    not_as_a_bearer = client.open(
        route, method=method, headers={"Authorization": CONTROL_TOKEN}
    )
    assert _refusal_code(not_as_a_bearer) == (401, "UNAUTHORIZED")

    admitted = client.open(route, method=method, headers=bearer(CONTROL_TOKEN))
    assert admitted.status_code != 401


@pytest.mark.parametrize(("method", "route"), _TOKEN_ROUTES)
def test_a_sandbox_nobody_has_claimed_admits_no_token(
    unclaimed_client: FlaskClient, method: str, route: str
) -> None:
    response = unclaimed_client.open(
        route, method=method, headers=bearer(CONTROL_TOKEN)
    )
    assert _refusal_code(response) == (401, "UNAUTHORIZED")


def test_the_digest_is_read_for_each_request_and_one_that_is_not_a_digest_admits_no_one(
    client: FlaskClient, sandbox_paths: SandboxPaths
) -> None:
    assert client.get("/sign-in", headers=bearer(CONTROL_TOKEN)).status_code == 200

    sandbox_paths.control_token_sha256_path.write_text("not a digest\n")
    assert _refusal_code(client.get("/sign-in", headers=bearer(CONTROL_TOKEN))) == (
        401,
        "UNAUTHORIZED",
    )

    sandbox_paths.control_token_sha256_path.unlink()
    assert client.get("/sign-in", headers=bearer(CONTROL_TOKEN)).status_code == 401


def test_a_token_is_admitted_by_its_digest_alone() -> None:
    digest = hashlib.sha256(CONTROL_TOKEN.encode()).hexdigest()
    assert is_control_token(digest, f"Bearer {CONTROL_TOKEN}") is True
    assert is_control_token(digest, None) is False
    assert is_control_token(digest, f"Bearer {CONTROL_TOKEN}x") is False
    assert is_control_token(digest, f"Basic {CONTROL_TOKEN}") is False
    # The digest itself admits no one: what the connector holds is not what the web client sends.
    assert is_control_token(digest, f"Bearer {digest}") is False


def test_routes_the_service_does_not_serve_are_refused_after_the_token(
    client: FlaskClient,
) -> None:
    assert _refusal_code(client.get("/exec")) == (401, "UNAUTHORIZED")
    assert _refusal_code(client.get("/exec", headers=bearer(CONTROL_TOKEN))) == (
        404,
        "NOT_FOUND",
    )
    assert _refusal_code(client.delete("/session", headers=bearer(CONTROL_TOKEN))) == (
        405,
        "METHOD_NOT_ALLOWED",
    )


@pytest.mark.parametrize("route", ["/health", "/session", "/sign-in", "/result"])
def test_a_permission_check_from_the_web_clients_origin_is_answered_without_a_token(
    unclaimed_client: FlaskClient, route: str
) -> None:
    response = unclaimed_client.options(
        route,
        headers={
            "Origin": CHROME_ORIGIN,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 204
    assert response.headers["Access-Control-Allow-Origin"] == CHROME_ORIGIN
    assert response.headers["Access-Control-Allow-Methods"] == "GET, POST, PUT"
    assert (
        response.headers["Access-Control-Allow-Headers"]
        == "Authorization, Content-Type"
    )
    assert "Access-Control-Allow-Credentials" not in response.headers
    assert "Set-Cookie" not in response.headers


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example.com",
        CHROME_ORIGIN + ".evil.example.com",
        CHROME_ORIGIN.replace("https://", "http://"),
        "null",
    ],
)
def test_a_permission_check_from_another_origin_is_given_nothing(
    unclaimed_client: FlaskClient, origin: str
) -> None:
    response = unclaimed_client.options(
        "/sign-in",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    assert "Access-Control-Allow-Origin" not in response.headers
    assert "Access-Control-Allow-Methods" not in response.headers
    assert "Access-Control-Allow-Headers" not in response.headers


def test_answers_are_readable_from_the_web_clients_origin_alone_and_set_no_cookie(
    client: FlaskClient,
) -> None:
    for headers in (bearer(CONTROL_TOKEN), {}):
        ours = client.get("/sign-in", headers={**headers, "Origin": CHROME_ORIGIN})
        assert ours.headers["Access-Control-Allow-Origin"] == CHROME_ORIGIN
        theirs = client.get(
            "/sign-in", headers={**headers, "Origin": "https://evil.example.com"}
        )
        assert "Access-Control-Allow-Origin" not in theirs.headers
        for response in (ours, theirs):
            assert "Access-Control-Allow-Credentials" not in response.headers
            assert "Set-Cookie" not in response.headers
            assert response.headers["Vary"] == "Origin"


def test_put_session_installs_the_key_the_state_and_the_settings_privately(
    client: FlaskClient, sandbox_paths: SandboxPaths
) -> None:
    response = client.put(
        "/session",
        json=session_body(
            browser_state=base64.b64encode(_STATE).decode("ascii"),
            fingerprint_seed="host-" + "a" * 32,
            timezone="Europe/Paris",
        ),
        headers=bearer(CONTROL_TOKEN),
    )

    assert response.status_code == 200
    assert response.get_json() == {}
    assert sandbox_paths.latchkey_key_path.read_text() == LATCHKEY_KEY + "\n"
    assert sandbox_paths.latchkey_browser_state_path.read_bytes() == _STATE
    assert read_session_settings(
        sandbox_paths.session_settings_path
    ) == SessionSettings(fingerprint_seed="host-" + "a" * 32, timezone="Europe/Paris")
    for written in (
        sandbox_paths.latchkey_key_path,
        sandbox_paths.latchkey_browser_state_path,
        sandbox_paths.session_settings_path,
    ):
        assert stat.S_IMODE(os.stat(written).st_mode) == 0o600


def test_sending_the_session_again_replaces_it(
    client: FlaskClient, sandbox_paths: SandboxPaths
) -> None:
    put_session(client)
    assert not sandbox_paths.latchkey_browser_state_path.exists()

    put_session(
        client,
        browser_state=base64.b64encode(_STATE).decode("ascii"),
        timezone="Asia/Tokyo",
    )
    assert sandbox_paths.latchkey_browser_state_path.read_bytes() == _STATE
    assert (
        read_session_settings(sandbox_paths.session_settings_path).timezone
        == "Asia/Tokyo"
    )

    # A session with no state removes the one the session before it installed.
    put_session(client)
    assert not sandbox_paths.latchkey_browser_state_path.exists()
    assert read_session_settings(sandbox_paths.session_settings_path).timezone is None


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"{", "not valid JSON"),
        (b"[]", "must be a JSON object"),
        (b"", "'latchkey_key' must be a non-empty string"),
        (
            json.dumps(session_body(latchkey_key="c2hvcnQ=")).encode(),
            "must be 32 bytes",
        ),
        (json.dumps(session_body(browser_state="%%%")).encode(), "is not base64"),
        (
            json.dumps(session_body(timezone="Europe/Paris\nTILION_SEED=1")).encode(),
            "not an IANA zone name",
        ),
        (
            json.dumps(
                session_body(browser_state="A" * SESSION_BODY_LIMIT_BYTES)
            ).encode(),
            f"larger than {SESSION_BODY_LIMIT_BYTES} bytes",
        ),
    ],
)
def test_a_session_that_is_not_one_is_refused_and_installs_nothing(
    client: FlaskClient, sandbox_paths: SandboxPaths, body: bytes, reason: str
) -> None:
    response = client.put(
        "/session",
        data=body,
        content_type="application/json",
        headers=bearer(CONTROL_TOKEN),
    )

    assert _refusal_code(response) == (400, "BAD_REQUEST")
    detail = response.get_json()["detail"]
    assert reason in detail
    assert LATCHKEY_KEY not in response.get_data(as_text=True)
    assert not sandbox_paths.latchkey_key_path.exists()


def test_a_session_as_large_as_a_whole_browser_state_is_taken(
    client: FlaskClient, sandbox_paths: SandboxPaths
) -> None:
    state = os.urandom(4 * 1024 * 1024)
    put_session(client, browser_state=base64.b64encode(state).decode("ascii"))
    assert sandbox_paths.latchkey_browser_state_path.read_bytes() == state


def test_a_sign_in_without_a_session_is_refused(client: FlaskClient) -> None:
    response = client.post(
        "/sign-in", json=sign_in_body(), headers=bearer(CONTROL_TOKEN)
    )
    assert _refusal_code(response) == (409, "NO_SESSION")
    assert _status(client) == {"state": "IDLE", "account": None, "detail": None}


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({}, "'service' must be a service's name"),
        (sign_in_body(service="--fresh"), "'service' must be a service's name"),
        (sign_in_body(service="slack\n"), "'service' must be a service's name"),
        (sign_in_body(account=7), "'account' must be an account's name or null"),
        (sign_in_body(account="--strict"), "'account' must be an account's name"),
        (sign_in_body(is_new_account="yes"), "'is_new_account' must be true or false"),
        (sign_in_body(registration=[]), "'registration' must be an object or null"),
    ],
)
def test_a_sign_in_request_that_is_not_one_is_refused_and_starts_nothing(
    client: FlaskClient, body: dict[str, object], reason: str
) -> None:
    put_session(client)
    response = client.post("/sign-in", json=body, headers=bearer(CONTROL_TOKEN))
    assert _refusal_code(response) == (400, "BAD_REQUEST")
    assert reason in response.get_json()["detail"]
    assert _status(client)["state"] == "IDLE"


def test_a_sign_in_runs_while_its_browser_is_open_and_succeeds_with_the_one_account_it_stored(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(
        client,
        browser_state=base64.b64encode(_STATE).decode("ascii"),
        fingerprint_seed="host-" + "b" * 32,
        timezone="Europe/Paris",
    )
    fake_sign_in.plan(_plan(fake_sign_in))

    _start(client, account="picked@example.com")
    record = fake_sign_in.wait_for_the_browser()

    assert _status(client) == {"state": "RUNNING", "account": None, "detail": None}
    # The session's state was in place when the browser opened, and its settings pinned the fingerprint.
    assert record.is_browser_state_present is True
    assert record.launcher_timezone == "Europe/Paris"
    assert record.launcher_seed.isdigit()
    assert record.initialized_count == 1
    assert record.registrations == []
    # A service that tells who logged in is not named the account the owner picked.
    assert record.browser_calls == [("slack", None)]

    fake_sign_in.close_the_browser()

    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED
    assert _status(client) == {
        "state": "SUCCEEDED",
        "account": "me@example.com",
        "detail": None,
    }


def test_a_github_sign_in_keeps_running_until_its_app_is_installed(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(_github_plan(fake_sign_in))

    _start(client, service="github")
    waiting = fake_sign_in.wait_for_the_installation_wait()

    assert waiting.account == "octocat"
    # The wait fits what is left of the session, which the sign-in counts from its own start.
    assert (
        0 < waiting.timeout_seconds <= SIGN_IN_SESSION_SECONDS - SIGN_IN_ENDING_SECONDS
    )
    assert _status(client) == {"state": "RUNNING", "account": None, "detail": None}
    # The account is stored, and is not handed out while its app reaches nothing.
    assert sandbox_session.paths.latchkey_credentials_store_path.read_text() == _STORE
    assert _refusal_code(client.get("/result", headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )

    fake_sign_in.end_the_installation_wait()

    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED
    assert _status(client) == {
        "state": "SUCCEEDED",
        "account": "octocat",
        "detail": None,
    }
    result = client.get("/result", headers=bearer(CONTROL_TOKEN))
    assert result.status_code == 200
    assert result.get_json()["account"] == "octocat"


def test_a_github_sign_in_whose_app_is_not_installed_in_time_fails_and_hands_out_no_account(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)

    failed = _sign_in_to_the_end(
        client,
        sandbox_session,
        fake_sign_in,
        _github_plan(
            fake_sign_in,
            installation_release_path=None,
            installation_outcome=GithubAppInstallationOutcome.NOT_INSTALLED,
        ),
        service="github",
    )

    assert failed == SignInState.FAILED
    assert _status(client) == {
        "state": "FAILED",
        "account": None,
        "detail": (
            "The Imbue Studio GitHub app was not installed for 'octocat' in time. Install it at"
            " https://github.com/apps/imbue-studio and sign in again."
        ),
    }
    for route in ("/result", "/browser-state"):
        assert _refusal_code(client.get(route, headers=bearer(CONTROL_TOKEN))) == (
            409,
            "NOT_SIGNED_IN",
        )

    # The owner installs the app and tries again in the same sandbox.
    put_session(client)
    retried = _sign_in_to_the_end(
        client,
        sandbox_session,
        fake_sign_in,
        _github_plan(fake_sign_in, installation_release_path=None),
        service="github",
    )

    assert retried == SignInState.SUCCEEDED
    assert _status(client)["account"] == "octocat"


def test_cancelling_a_sign_in_that_waits_for_its_github_app_ends_it_as_cancelled(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(_github_plan(fake_sign_in))
    _start(client, service="github")
    waiting = fake_sign_in.wait_for_the_installation_wait()
    assert not is_process_gone(waiting.program_pid)

    response = client.post("/sign-in/cancel", json={}, headers=bearer(CONTROL_TOKEN))

    assert response.status_code == 200
    assert is_process_gone(waiting.program_pid)
    assert _status(client) == {"state": "CANCELLED", "account": None, "detail": None}
    assert _refusal_code(client.get("/result", headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )

    # The owner may start over in the same sandbox.
    retried = _sign_in_to_the_end(
        client,
        sandbox_session,
        fake_sign_in,
        _github_plan(fake_sign_in, installation_release_path=None),
        service="github",
    )
    assert retried == SignInState.SUCCEEDED


def test_a_second_sign_in_is_refused_while_one_runs_and_after_one_succeeded(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(_plan(fake_sign_in))
    _start(client)
    first = fake_sign_in.wait_for_the_browser()

    while_running = client.post(
        "/sign-in", json=sign_in_body(), headers=bearer(CONTROL_TOKEN)
    )
    assert _refusal_code(while_running) == (409, "SIGN_IN_RUNNING")
    session_while_running = client.put(
        "/session", json=session_body(), headers=bearer(CONTROL_TOKEN)
    )
    assert _refusal_code(session_while_running) == (409, "SIGN_IN_RUNNING")
    # The refused start left the running sign-in alone.
    assert not is_process_gone(first.program_pid)

    fake_sign_in.close_the_browser()
    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED

    after_success = client.post(
        "/sign-in", json=sign_in_body(), headers=bearer(CONTROL_TOKEN)
    )
    assert _refusal_code(after_success) == (409, "SIGNED_IN")
    session_after_success = client.put(
        "/session", json=session_body(), headers=bearer(CONTROL_TOKEN)
    )
    assert _refusal_code(session_after_success) == (409, "SIGNED_IN")
    assert _status(client)["state"] == "SUCCEEDED"


def test_a_failed_sign_in_carries_latchkeys_reason_and_a_retry_is_taken(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)

    failed = _sign_in_to_the_end(
        client,
        sandbox_session,
        fake_sign_in,
        _plan(fake_sign_in, is_stored=False, detail="Login cancelled by the user"),
    )

    assert failed == SignInState.FAILED
    assert _status(client) == {
        "state": "FAILED",
        "account": None,
        "detail": "Login cancelled by the user",
    }
    assert _refusal_code(client.get("/result", headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )

    # The owner tries again in the same sandbox, and the web client sends the session with the retry.
    put_session(client)
    retried = _sign_in_to_the_end(
        client, sandbox_session, fake_sign_in, _plan(fake_sign_in)
    )

    assert retried == SignInState.SUCCEEDED
    assert _status(client) == {
        "state": "SUCCEEDED",
        "account": "me@example.com",
        "detail": None,
    }


def test_a_sign_in_that_stores_nothing_without_a_reason_still_says_why_it_failed(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    state = _sign_in_to_the_end(
        client, sandbox_session, fake_sign_in, _plan(fake_sign_in, is_stored=False)
    )
    assert state == SignInState.FAILED
    assert _status(client)["detail"] == "latchkey stored no credential"


def test_a_registration_is_written_before_the_browser_opens(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    registration = {
        "origin": "https://api.example.com",
        "login": {
            "url": "https://api.example.com/login",
            "flow": "token-capture",
            "flow_params": {
                "tokenUrl": "https://api.example.com/session",
                "tokenField": "token",
            },
        },
        "credential_header": None,
    }
    put_session(client)
    fake_sign_in.plan(
        _plan(
            fake_sign_in,
            listing={"custom_https_api_example_com": {"": {"credentialType": "x"}}},
        )
    )

    _start(client, service="custom_https_api_example_com", registration=registration)
    record = fake_sign_in.wait_for_the_browser()

    assert record.registrations == [("custom_https_api_example_com", registration)]
    fake_sign_in.close_the_browser()
    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED
    # The default account of a service that names none is the empty name, as latchkey lists it.
    assert _status(client)["account"] == ""


def test_a_registration_that_is_refused_fails_the_sign_in_with_the_reason_and_opens_no_browser(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    refusal = "The machine's registration of custom_https_api_example_com is refused: its name is not the one https://evil.example.com gives."
    fake_sign_in.plan(
        _plan(fake_sign_in, release_path=None, registration_refusal=refusal)
    )

    _start(
        client,
        service="custom_https_api_example_com",
        registration={"origin": "https://evil.example.com", "login": None},
    )

    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.FAILED
    assert _status(client) == {"state": "FAILED", "account": None, "detail": refusal}
    assert read_record(fake_sign_in.record_path) is None


def test_a_new_accounts_sign_in_starts_without_the_sessions_browser_state_and_answers_none(
    client: FlaskClient,
    sandbox_session: SandboxSession,
    sandbox_paths: SandboxPaths,
    fake_sign_in: FakeSignInFiles,
) -> None:
    put_session(client, browser_state=base64.b64encode(_STATE).decode("ascii"))
    fake_sign_in.plan(_plan(fake_sign_in))

    _start(client, is_new_account=True)
    record = fake_sign_in.wait_for_the_browser()

    assert record.is_browser_state_present is False
    fake_sign_in.close_the_browser()
    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED
    # The browser left a state, which knew only the new account, so none is answered.
    assert sandbox_paths.latchkey_browser_state_path.is_file()
    response = client.get("/browser-state", headers=bearer(CONTROL_TOKEN))
    assert response.status_code == 200
    assert response.get_json() == {"browser_state": None}


def test_only_a_service_that_cannot_tell_who_logged_in_is_named_the_picked_account(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(
        _plan(
            fake_sign_in,
            services_info={
                "authOptions": ["browser"],
                "capabilities": {"detectsLoginAccount": False},
            },
            listing={"slack": {"work": {"credentialType": "browser"}}},
        )
    )

    _start(client, account="work")
    record = fake_sign_in.wait_for_the_browser()

    assert record.browser_calls == [("slack", "work")]
    fake_sign_in.close_the_browser()
    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED
    assert _status(client)["account"] == "work"


def test_a_service_that_takes_typed_credentials_fails_the_sign_in_and_opens_no_browser(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(
        _plan(fake_sign_in, release_path=None, services_info={"authOptions": ["set"]})
    )

    _start(client, service="aws")

    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.FAILED
    detail = _status(client)["detail"]
    assert isinstance(detail, str)
    assert "aws takes typed credentials" in detail
    assert read_record(fake_sign_in.record_path) is None


@pytest.mark.parametrize(
    ("listing", "count"),
    [
        ({"linear": {"": {}}}, 0),
        ({"slack": {"a@example.com": {}, "b@example.com": {}}}, 2),
    ],
)
def test_a_sign_in_succeeds_only_with_exactly_one_account_of_the_service(
    client: FlaskClient,
    sandbox_session: SandboxSession,
    fake_sign_in: FakeSignInFiles,
    listing: dict[str, object],
    count: int,
) -> None:
    put_session(client)
    state = _sign_in_to_the_end(
        client, sandbox_session, fake_sign_in, _plan(fake_sign_in, listing=listing)
    )
    assert state == SignInState.FAILED
    status = _status(client)
    assert status["account"] is None
    assert f"holds {count} accounts of slack" in str(status["detail"])


def test_a_sign_in_program_that_dies_is_a_sign_in_that_failed(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(_plan(fake_sign_in, is_crashing=True))

    _start(client)

    assert wait_for_sign_in_to_end(sandbox_session) == SignInState.FAILED
    assert _status(client) == {
        "state": "FAILED",
        "account": None,
        "detail": f"The sign-in ended without saying how (it exited {CRASH_EXIT_CODE}).",
    }


def test_cancelling_ends_the_sign_in_program_and_the_browser_it_launched(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    fake_sign_in.plan(_plan(fake_sign_in, is_browser_process_started=True))
    _start(client)
    record = fake_sign_in.wait_for_the_browser()
    assert record.browser_pid is not None
    assert not is_process_gone(record.program_pid)
    assert not is_process_gone(record.browser_pid)
    # The browser left the program's process group, as the one Playwright launches does.
    assert os.getpgid(record.browser_pid) != os.getpgid(record.program_pid)
    assert os.getpgid(record.program_pid) != os.getpgid(0)

    response = client.post("/sign-in/cancel", json={}, headers=bearer(CONTROL_TOKEN))

    assert response.status_code == 200
    assert response.get_json() == {}
    assert is_process_gone(record.program_pid)
    assert is_process_gone(record.browser_pid)
    assert _status(client) == {"state": "CANCELLED", "account": None, "detail": None}

    again = client.post("/sign-in/cancel", headers=bearer(CONTROL_TOKEN))
    assert again.status_code == 200
    assert again.get_json() == {}
    assert _status(client)["state"] == "CANCELLED"
    assert _refusal_code(client.get("/result", headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )

    # The owner may start over in the same sandbox.
    retried = _sign_in_to_the_end(
        client, sandbox_session, fake_sign_in, _plan(fake_sign_in)
    )
    assert retried == SignInState.SUCCEEDED


def test_cancelling_changes_nothing_when_no_sign_in_runs(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    assert (
        client.post(
            "/sign-in/cancel", json={}, headers=bearer(CONTROL_TOKEN)
        ).status_code
        == 200
    )
    assert _status(client)["state"] == "IDLE"

    put_session(client)
    _sign_in_to_the_end(client, sandbox_session, fake_sign_in, _plan(fake_sign_in))
    assert (
        client.post(
            "/sign-in/cancel", json={}, headers=bearer(CONTROL_TOKEN)
        ).status_code
        == 200
    )
    # A sign-in that succeeded is not undone by a cancel that arrives late.
    assert _status(client)["state"] == "SUCCEEDED"


@pytest.mark.parametrize("route", ["/result", "/browser-state"])
def test_the_result_and_the_browser_state_are_refused_before_a_sign_in_has_succeeded(
    client: FlaskClient, fake_sign_in: FakeSignInFiles, route: str
) -> None:
    assert _refusal_code(client.get(route, headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )
    put_session(client)
    assert _refusal_code(client.get(route, headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )
    fake_sign_in.plan(_plan(fake_sign_in))
    _start(client)
    fake_sign_in.wait_for_the_browser()
    assert _refusal_code(client.get(route, headers=bearer(CONTROL_TOKEN))) == (
        409,
        "NOT_SIGNED_IN",
    )


def test_the_result_is_the_account_and_the_store_as_the_sandbox_holds_them(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client, browser_state=base64.b64encode(_STATE).decode("ascii"))
    state = _sign_in_to_the_end(
        client, sandbox_session, fake_sign_in, _plan(fake_sign_in)
    )
    assert state == SignInState.SUCCEEDED

    result = client.get("/result", headers=bearer(CONTROL_TOKEN))
    assert result.status_code == 200
    assert result.get_json() == {
        "account": "me@example.com",
        "bundle": {
            "store": base64.b64encode(_STORE.encode()).decode("ascii"),
            "data_format_version": base64.b64encode(_FORMAT_STAMP.encode()).decode(
                "ascii"
            ),
        },
    }

    browser_state = client.get("/browser-state", headers=bearer(CONTROL_TOKEN))
    assert browser_state.status_code == 200
    assert browser_state.get_json() == {
        "browser_state": base64.b64encode(_STATE_AFTER.encode()).decode("ascii")
    }
    # Both may be read again, for a delivery that is repeated.
    assert client.get("/result", headers=bearer(CONTROL_TOKEN)).get_json() == (
        result.get_json()
    )


def test_a_sign_in_that_left_no_browser_state_answers_none(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    state = _sign_in_to_the_end(
        client,
        sandbox_session,
        fake_sign_in,
        _plan(
            fake_sign_in,
            store_files={
                "credentials.json.enc": _STORE,
                "data-format-version": _FORMAT_STAMP,
            },
        ),
    )
    assert state == SignInState.SUCCEEDED
    response = client.get("/browser-state", headers=bearer(CONTROL_TOKEN))
    assert response.get_json() == {"browser_state": None}


def test_a_result_whose_store_is_missing_is_the_sandboxs_failure(
    client: FlaskClient, sandbox_session: SandboxSession, fake_sign_in: FakeSignInFiles
) -> None:
    put_session(client)
    state = _sign_in_to_the_end(
        client, sandbox_session, fake_sign_in, _plan(fake_sign_in, store_files={})
    )
    assert state == SignInState.SUCCEEDED
    assert _refusal_code(client.get("/result", headers=bearer(CONTROL_TOKEN))) == (
        500,
        "INTERNAL_ERROR",
    )


def test_a_sign_in_program_that_cannot_be_started_is_a_sign_in_that_failed(
    sandbox_paths: SandboxPaths,
) -> None:
    session = SandboxSession(
        paths=sandbox_paths,
        sign_in_command=(str(sandbox_paths.runtime_dir / "no-such-program"),),
        base_environment={},
    )
    sandbox_paths.latchkey_key_path.write_text(LATCHKEY_KEY + "\n")

    session.start_sign_in(
        SignInRequest(
            service="slack", account=None, is_new_account=False, registration=None
        )
    )

    status = session.sign_in_status()
    assert status.state == SignInState.FAILED
    assert status.detail == "The sandbox could not start the sign-in."


@pytest.mark.parametrize(
    ("environ", "is_accepted"),
    [
        ({CHROME_ORIGIN_ENV_VAR: "https://studio.example.com"}, True),
        ({CHROME_ORIGIN_ENV_VAR: "http://localhost:5173"}, True),
        ({}, False),
        ({CHROME_ORIGIN_ENV_VAR: ""}, False),
        ({CHROME_ORIGIN_ENV_VAR: "https://studio.example.com/"}, False),
        ({CHROME_ORIGIN_ENV_VAR: "https://studio.example.com/app"}, False),
        ({CHROME_ORIGIN_ENV_VAR: "studio.example.com"}, False),
        ({CHROME_ORIGIN_ENV_VAR: "https://studio.example.com\nX: 1"}, False),
    ],
)
def test_the_web_clients_origin_must_be_a_bare_origin(
    environ: dict[str, str], is_accepted: bool
) -> None:
    if is_accepted:
        assert chrome_origin_from_environ(environ) == environ[CHROME_ORIGIN_ENV_VAR]
    else:
        with pytest.raises(ServiceConfigurationError, match="bare origin"):
            chrome_origin_from_environ(environ)


def test_no_body_token_or_key_reaches_a_log(
    service_app: Flask,
    sandbox_paths: SandboxPaths,
    sandbox_session: SandboxSession,
    fake_sign_in: FakeSignInFiles,
    logged_messages: list[str],
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    claim(sandbox_paths, CONTROL_TOKEN)
    state_text = base64.b64encode(_STATE).decode("ascii")
    registration_marker = "registration-marker-7f3a"
    caplog.set_level(logging.DEBUG)
    fake_sign_in.plan(
        _plan(
            fake_sign_in,
            listing={"custom_https_api_example_com": {"": {}}},
        )
    )
    with serve_in_background("127.0.0.1", 0, service_app) as server:
        url = f"http://127.0.0.1:{server.port}"
        headers = bearer(CONTROL_TOKEN)
        assert httpx2.get(f"{url}/sign-in").status_code == 401
        assert (
            httpx2.get(
                f"{url}/sign-in", headers=bearer("a-wrong-token-9c1d")
            ).status_code
            == 401
        )
        assert (
            httpx2.put(
                f"{url}/session",
                json=session_body(
                    browser_state=state_text, fingerprint_seed="seed-marker-51ab"
                ),
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            httpx2.put(
                f"{url}/session",
                json=session_body(browser_state=state_text, timezone="not a zone 2e8d"),
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            httpx2.post(
                f"{url}/sign-in",
                json=sign_in_body(
                    service="custom_https_api_example_com",
                    account="account-marker-0b6e",
                    registration={
                        "origin": "https://api.example.com",
                        "note": registration_marker,
                    },
                ),
                headers=headers,
            ).status_code
            == 202
        )
        fake_sign_in.wait_for_the_browser()
        fake_sign_in.close_the_browser()
        assert wait_for_sign_in_to_end(sandbox_session) == SignInState.SUCCEEDED
        assert httpx2.get(f"{url}/result", headers=headers).status_code == 200
        assert httpx2.get(f"{url}/browser-state", headers=headers).status_code == 200

    captured = capfd.readouterr()
    logs = "\n".join([*logged_messages, caplog.text, captured.out, captured.err])
    # The server logged each request, so the logs are not empty for want of logging.
    assert "PUT /session" in logs
    for secret in (
        CONTROL_TOKEN,
        "a-wrong-token-9c1d",
        LATCHKEY_KEY,
        state_text,
        "seed-marker-51ab",
        "not a zone 2e8d",
        "account-marker-0b6e",
        registration_marker,
        base64.b64encode(_STORE.encode()).decode("ascii"),
        base64.b64encode(_STATE_AFTER.encode()).decode("ascii"),
    ):
        assert secret not in logs
