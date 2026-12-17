"""The shared failure vocabulary.

The auth strings below were captured from the pinned CLIs by driving them against a bogus
credential, not written from documentation. The negatives matter as much: a rate limit, a
network failure and a model refusal all end a call, and calling one of those an auth failure
sends the user to sign in again over something signing in cannot fix.
"""

import pytest

from ai_integration.data_types import AIFailureKind
from ai_integration.failures import (
    classify_api_error,
    classify_failure_text,
    is_auth_error_text,
    is_provider_fault,
    kind_for_status,
)

_CODEX_401 = (
    "unexpected status 401 Unauthorized: Incorrect API key provided: sk-bogus000. "
    "You can find your API key at https://platform.openai.com/account/api-keys., "
    "url: https://api.openai.com/v1/responses, cf-ray: a31d, request id: req_e96, "
    "auth error: 401, auth error code: invalid_api_key"
)
_PI_401 = '401 {"type":"error","error":{"type":"authentication_error","message":"API key is invalid."},"request_id":null}'
_GEMINI_400 = (
    '400 {"error":{"code":400,"message":"API key not valid. Please pass a valid API key.",'
    '"status":"INVALID_ARGUMENT","details":[{"reason":"API_KEY_INVALID","domain":"googleapis.com"}]}}'
)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_CODEX_401, id="codex-bogus-key"),
        pytest.param(_PI_401, id="pi-bogus-key"),
        pytest.param(_GEMINI_400, id="gemini-api-bogus-key"),
        pytest.param(
            "API key not valid. Please pass a valid API key.",
            id="gemini-api-key-message",
        ),
        pytest.param("reason: API_KEY_INVALID", id="gemini-api-key-reason"),
        pytest.param("Please sign in to view available models.", id="agy-signed-out"),
        pytest.param("Error: authentication failed or timed out", id="agy-auth-failed"),
        pytest.param("API Error: 401 Unauthorized", id="claude-style-401"),
        pytest.param("Not logged in", id="prose"),
        # A spent entitlement rather than a rejected credential: the way forward is the same.
        pytest.param("Credit balance is too low", id="claude-credit-balance"),
        pytest.param("This organization has been disabled", id="claude-org-disabled"),
        pytest.param(
            "OAuth token does not meet scope requirements", id="claude-oauth-scope"
        ),
        pytest.param("Budget has been exceeded for this key", id="litellm-budget"),
        pytest.param("ExceededBudget", id="litellm-budget-code"),
        pytest.param(
            "Authentication Error, Invalid proxy server token passed",
            id="litellm-proxy-token",
        ),
        pytest.param(
            '400 {"type":"error","error":{"type":"invalid_request_error","message":"You have reached your specified '
            'API usage limits. You will regain access on 2026-11-01 at 00:00 UTC."}}',
            id="anthropic-usage-limits",
        ),
    ],
)
def test_a_credential_failure_is_recognised(text: str) -> None:
    assert is_auth_error_text(text) is True


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("rate limit exceeded, please try again in 30s", id="rate-limit"),
        pytest.param("Connection reset by peer", id="network"),
        pytest.param("500 Internal Server Error", id="server-fault"),
        pytest.param("I cannot help with that request.", id="model-refusal"),
        pytest.param("The tool call failed: file not found", id="tool-failure"),
        pytest.param(
            '400 {"type":"error","error":{"type":"invalid_request_error",'
            '"message":"messages: text content blocks must be non-empty"}}',
            id="ordinary-refused-request",
        ),
    ],
)
def test_an_error_signing_in_cannot_fix_is_not_an_auth_failure(text: str) -> None:
    assert is_auth_error_text(text) is False


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        pytest.param(
            "API Error: 529 Overloaded", AIFailureKind.OVERLOADED, id="overloaded"
        ),
        pytest.param(
            "API Error: 500 Internal server error",
            AIFailureKind.API_ERROR,
            id="internal-server-error",
        ),
        pytest.param(
            "API Error: 503 Service Unavailable",
            AIFailureKind.OVERLOADED,
            id="service-unavailable",
        ),
        pytest.param(
            "API Error: 429 rate_limit_error", AIFailureKind.RATE_LIMIT, id="rate-limit"
        ),
        pytest.param(
            "API Error: 400 Bad Request",
            AIFailureKind.INVALID_REQUEST,
            id="invalid-request",
        ),
        pytest.param(
            '{"type": "overloaded_error", "message": "Overloaded"}',
            AIFailureKind.OVERLOADED,
            id="embedded-error-type",
        ),
        pytest.param(
            '{"type":"error","error":{"type":"request_too_large","message":"Request exceeds the maximum size"}}',
            AIFailureKind.REQUEST_TOO_LARGE,
            id="request-too-large-error-type",
        ),
        # pi writes no `API Error:` prefix, just the status and the body.
        pytest.param(
            '529 {"type":"error","error":{"type":"overloaded_error"}}',
            AIFailureKind.OVERLOADED,
            id="pi-bare-status",
        ),
        pytest.param(
            '400 {"type":"error","error":{"type":"invalid_request_error","message":"max_tokens: must be at most 64000"}}',
            AIFailureKind.INVALID_REQUEST,
            id="ordinary-refused-request",
        ),
    ],
)
def test_an_api_failure_is_named_by_its_status_or_error_type(
    text: str, kind: AIFailureKind
) -> None:
    assert classify_api_error(text) is kind


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("API Error: 401 Unauthorized", id="401"),
        pytest.param('{"type": "authentication_error"}', id="authentication-error"),
        # Anthropic reports exhausted third-party usage as a 400 invalid_request_error, in both
        # tables; naming it here too would put two contradictory next steps under one failure.
        pytest.param(
            '400 {"type":"invalid_request_error","message":"credit balance is too low"}',
            id="spent-credit-in-both-tables",
        ),
    ],
)
def test_the_api_classifier_leaves_the_auth_family_alone(text: str) -> None:
    assert classify_api_error(text) is None


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("Here's the fix. The bug was in the auth middleware.", id="prose"),
        pytest.param("", id="empty"),
        # The bare form is anchored to the start, or any message quoting a status would read as a failure.
        pytest.param(
            "Retry with 500 tokens and see if 429 shows up again", id="status-mid-text"
        ),
    ],
)
def test_text_that_is_no_failure_names_no_kind(text: str) -> None:
    assert classify_api_error(text) is None


@pytest.mark.parametrize("status", [429, 500, 529])
def test_a_stated_status_names_the_kind_its_wording_would(status: int) -> None:
    assert kind_for_status(status) is classify_api_error(
        f"API Error: {status} something"
    )


def test_a_status_alone_leaves_the_auth_question_to_its_caller() -> None:
    """With no text to screen, 401 names nothing and 403 names permission: a caller reading a
    status settles the auth question first, or a revoked token loses its sign-in action."""
    assert (kind_for_status(401), kind_for_status(403), kind_for_status(None)) == (
        None,
        AIFailureKind.PERMISSION,
        None,
    )


@pytest.mark.parametrize(
    ("text", "status", "kind"),
    [
        pytest.param("invalid x-api-key", 401, AIFailureKind.AUTH, id="401"),
        pytest.param(
            "Credit balance is too low", 400, AIFailureKind.AUTH, id="spent-credit"
        ),
        pytest.param("slow down", 429, AIFailureKind.RATE_LIMIT, id="status-only"),
        pytest.param(
            "API Error: 529 Overloaded", None, AIFailureKind.OVERLOADED, id="text-only"
        ),
        pytest.param("something odd happened", None, None, id="nothing-named"),
    ],
)
def test_a_failure_known_by_its_text_and_status_is_classified(
    text: str, status: int | None, kind: AIFailureKind | None
) -> None:
    assert classify_failure_text(text, status=status) is kind


def test_only_the_providers_servers_failing_is_its_fault() -> None:
    assert {kind for kind in AIFailureKind if is_provider_fault(kind)} == {
        AIFailureKind.API_ERROR,
        AIFailureKind.OVERLOADED,
    }
    assert is_provider_fault(None) is False
