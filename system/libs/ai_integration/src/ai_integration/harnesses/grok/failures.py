"""Why a Grok Build turn failed, from its finish reason and error details."""

import re
from typing import Final

from ai_integration.data_types import AIFailureKind
from ai_integration.failures import classify_api_error, is_auth_error_text

# How grok names a turn that failed because the credential was rejected.
_AUTH_FAILED_FINISH_REASON: Final = "authentication_failed"
# Grok Build's details for a spent plan (2.0.13), which it otherwise names ``rate_limit`` like a throttle.
_USAGE_LIMIT_DETAILS_RE: Final = re.compile(r"hit your usage limit", re.IGNORECASE)
_KIND_BY_FINISH_REASON: Final[dict[str, AIFailureKind]] = {
    "rate_limit": AIFailureKind.RATE_LIMIT,
    "invalid_request": AIFailureKind.INVALID_REQUEST,
}


def classify_grok_failure(
    *,
    finish_reason: str,
    # "" when the turn carried none
    error_details: str,
) -> AIFailureKind | None:
    """The kind of a grok turn's failure, or ``None`` when neither its finish reason nor its details name one."""
    if finish_reason == _AUTH_FAILED_FINISH_REASON or is_auth_error_text(error_details):
        return AIFailureKind.AUTH
    if _USAGE_LIMIT_DETAILS_RE.search(error_details):
        return AIFailureKind.USAGE_LIMIT
    return _KIND_BY_FINISH_REASON.get(finish_reason) or classify_api_error(
        error_details
    )
