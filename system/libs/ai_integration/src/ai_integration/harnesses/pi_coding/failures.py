"""Why a pi model call failed, from the ``errorMessage`` of the assistant message it ended.

pi passes the provider's own body through (``401 {"type":"error", ...}``), so the shared
vocabulary reads it. Two exceptions are read from their wording: a spent ChatGPT plan, whose
message pi writes itself, and Anthropic refusing a conversation too long for the model, an
ordinary 400 by its status.
"""

import re
from typing import Final

from ai_integration.data_types import AIFailureKind
from ai_integration.failures import (
    classify_api_error,
    is_anthropic_context_too_long_text,
    is_auth_error_text,
)

# pi's own message for the ChatGPT backend's ``usage_limit_reached`` (pi-ai 0.87.1), thrown in
# place of the provider's body.
_CHATGPT_USAGE_LIMIT_RE: Final = re.compile(
    r"hit your chatgpt usage limit", re.IGNORECASE
)


def classify_pi_failure(error_message: str) -> AIFailureKind | None:
    """The kind of a failed pi model call, or ``None`` when its message names none."""
    if is_auth_error_text(error_message):
        return AIFailureKind.AUTH
    if _CHATGPT_USAGE_LIMIT_RE.search(error_message):
        return AIFailureKind.USAGE_LIMIT
    if is_anthropic_context_too_long_text(error_message):
        return AIFailureKind.CONTEXT_TOO_LONG
    return classify_api_error(error_message)
