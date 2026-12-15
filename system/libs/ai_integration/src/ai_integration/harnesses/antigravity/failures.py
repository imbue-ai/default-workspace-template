"""Why an agy turn failed, from the text of its error."""

import re
from typing import Final

from ai_integration.data_types import AIFailureKind
from ai_integration.failures import is_auth_error_text

# agy's wording for a model whose quota ran out, from the strings in its binary.
_USAGE_LIMIT_ERROR_RE: Final = re.compile(
    r"exhausted your quota|usage limit reached", re.IGNORECASE
)


def classify_agy_failure(error_text: str) -> AIFailureKind | None:
    """``AUTH`` for a credential agy says it cannot use, ``USAGE_LIMIT`` for a spent quota, else ``None``."""
    if is_auth_error_text(error_text):
        return AIFailureKind.AUTH
    if _USAGE_LIMIT_ERROR_RE.search(error_text):
        return AIFailureKind.USAGE_LIMIT
    return None
