"""Why a Claude Code request failed, from the fields Claude Code stamps on the failure.

Claude Code marks a failed request with its own normalized kind (``error`` on a transcript
record), the HTTP status when there was one, and ``api_error``. The chat reads them off a
transcript record (``error``, ``apiErrorStatus``, ``apiError``) and ``claude -p`` puts the last
two on its JSON result (``api_error_status``, ``api_error``), so both feed :func:`classify_claude_failure`.

Reading the fields beats matching the prose: Claude Code's whole limit family ("You've hit your
monthly spend limit", "You've hit your session limit · resets 2:50pm") carries a 429 under
wording with no status in it. ``error``'s vocabulary is Claude Code's published one (its SDK
schema and its ``StopFailure`` hook matcher list the same set)::

    authentication_failed  oauth_org_not_allowed  account_on_hold  billing_error
    rate_limit  overloaded  invalid_request  model_not_found  server_error
    max_output_tokens  unknown

A 429 covers both a transient throttle and a plan that has run out. Claude Code tells them apart
in ``api_error``, which it sets to ``usage_limit_reached`` only on the latter (its 429 handler,
2.1.328).
"""

from typing import Final

from ai_integration.data_types import AIFailureKind
from ai_integration.failures import (
    UNAUTHORIZED_STATUS,
    classify_api_error,
    is_anthropic_context_too_long_text,
    is_auth_error_text,
    kind_for_status,
)

# The kinds whose only way forward is different credentials. A spent balance is no authentication
# failure in the HTTP sense, but it is the same dead end as a rejected token.
_AUTH_ERROR_KINDS: Final = frozenset(
    {
        "authentication_failed",
        "oauth_org_not_allowed",
        "account_on_hold",
        "billing_error",
    }
)

# Claude Code's kind -> ours, for a failure with no HTTP status. ``server_error`` is absent: Claude
# Code also stamps it on failures that never reached a server (a laptop that slept mid-response, a
# DNS failure), so without a 5xx to confirm it, it would blame the provider for a local fault.
_KIND_BY_CLAUDE_ERROR: Final[dict[str, AIFailureKind]] = {
    "rate_limit": AIFailureKind.RATE_LIMIT,
    "overloaded": AIFailureKind.OVERLOADED,
    "invalid_request": AIFailureKind.INVALID_REQUEST,
    "model_not_found": AIFailureKind.NOT_FOUND,
}

_USAGE_LIMIT_API_ERROR: Final = "usage_limit_reached"


def classify_claude_failure(
    *,
    # Claude Code's own kind for the failure; "" when it named none
    error_kind: str,
    status: int | None,
    # Claude Code's ``api_error``; None when it set none
    api_error: str | None,
    text: str,
) -> AIFailureKind | None:
    """The kind of a failure Claude Code reported, or ``None`` when nothing it said names one.

    The auth question is settled first, by the kind, a 401 or the wording. The kind decides it
    only in the positive direction: Claude Code files a dozen credential problems under
    ``invalid_request`` (among them "Invalid API key · Fix external API key"), which only the
    wording rescues. A 401 settles it whatever the kind and the wording: ``claude -p``'s result
    names no kind, and Claude Code's wording for a revoked or expired sign-in ("OAuth token
    revoked · Please run /login") names no credential. And it is settled before the status
    table, since a revoked token can carry a 403, which :func:`kind_for_status` names
    ``PERMISSION``.
    """
    if (
        error_kind in _AUTH_ERROR_KINDS
        or status == UNAUTHORIZED_STATUS
        or is_auth_error_text(text)
    ):
        return AIFailureKind.AUTH
    if api_error == _USAGE_LIMIT_API_ERROR:
        return AIFailureKind.USAGE_LIMIT
    # A prompt too long for the model is stamped as an ordinary 400, so its wording is read first.
    if is_anthropic_context_too_long_text(text):
        return AIFailureKind.CONTEXT_TOO_LONG
    return (
        kind_for_status(status)
        or _KIND_BY_CLAUDE_ERROR.get(error_kind)
        or classify_api_error(text)
    )
