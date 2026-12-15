"""Why a codex turn failed, from its error's tag and message.

codex's rollout carries a turn error's ``codex_error_info`` tag beside its message, and the chat
reads both. ``codex exec --json`` drops the tag (0.169.0 builds its ``turn.failed`` and
``error`` events from the message and its additional details only), so the library's runner
passes an empty tag and the message alone decides.
"""

import re
from typing import Final

from ai_integration.data_types import AIFailureKind
from ai_integration.failures import classify_api_error, is_auth_error_text

# codex's own ``codex_error_info`` tags (its ``CodexErrorInfo`` enum, 0.169.0), preferred over the
# prose because the tag survives codex rewording its messages. codex files a spent plan, a spent
# API quota and a plan without codex all under ``usage_limit_exceeded``.
_CODEX_ERROR_KINDS: Final[dict[str, AIFailureKind]] = {
    "internal_server_error": AIFailureKind.API_ERROR,
    "rate_limit_exceeded": AIFailureKind.RATE_LIMIT,
    "server_overloaded": AIFailureKind.OVERLOADED,
    "context_window_exceeded": AIFailureKind.CONTEXT_TOO_LONG,
    "model_not_found": AIFailureKind.NOT_FOUND,
    "usage_limit_exceeded": AIFailureKind.USAGE_LIMIT,
}
# The tag codex gives a credential it could not use or refresh.
_CODEX_UNAUTHORIZED_TAG: Final = "unauthorized"
# codex's wording for a spent plan (0.169.0), read when the tag names no kind.
_USAGE_LIMIT_PROSE_RE: Final = re.compile(r"hit your usage limit", re.IGNORECASE)


def classify_codex_failure(
    *,
    # The error's ``codex_error_info`` when it is a bare tag; "" when there is none
    error_tag: str,
    message: str,
) -> AIFailureKind | None:
    """The kind of a codex turn error, or ``None`` when neither its tag nor its message names one."""
    if error_tag == _CODEX_UNAUTHORIZED_TAG or is_auth_error_text(message):
        return AIFailureKind.AUTH
    if error_tag in _CODEX_ERROR_KINDS:
        return _CODEX_ERROR_KINDS[error_tag]
    if _USAGE_LIMIT_PROSE_RE.search(message):
        return AIFailureKind.USAGE_LIMIT
    return classify_api_error(message)
