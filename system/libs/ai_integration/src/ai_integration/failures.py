"""Why a model call failed, read from what the provider or its CLI said.

Every harness fails in its own surface form, but the kinds are shared, and so is most of the
wording: HTTP statuses, a provider's structured error type, and a CLI telling the user in its
own words to sign in. This module holds that shared part; ``ai_integration.harnesses.<name>.failures``
reads each harness's own fields and wording on top of it. The library's runners raise the
error a classification names, and the chat app stamps the same kinds on a failed turn.

Two families, kept apart. The auth family (``AIFailureKind.AUTH``) is a credential the
provider refused, or an entitlement behind it that is spent: either way the only way forward
is different credentials. Every other kind is an API failure. :func:`classify_api_error`
returns ``None`` for anything the auth vocabulary claims, so a failure is never both:
Anthropic reports exhausted third-party usage as a 400 ``invalid_request_error``, which is in
both tables. :func:`kind_for_status` sees a status and no text, so it leaves that decision to
its caller.

The auth patterns were measured against the pinned CLIs rather than written from docs:

* codex writes ``unexpected status 401 Unauthorized: Incorrect API key provided: ... auth
  error: 401, auth error code: invalid_api_key``.
* pi writes the provider's raw body, ``401 {"type":"error","error":{"type":"authentication_error", ...}}``.
* agy prints ``Please sign in to view available models.``, and surfaces a provider 401 in its
  error steps.
"""

import re
from typing import Final

from ai_integration.data_types import AIFailureKind
from ai_integration.errors import (
    ProviderAuthError,
    ProviderCallError,
    ProviderUsageLimitError,
)

# Matched case-insensitively. Broad on the status and the provider's error type, the parts that do
# not change when a provider rewords its prose.
_AUTH_ERROR_SOURCES: Final[tuple[str, ...]] = (
    # Status codes, however the CLI frames them ("401 Unauthorized", "status 401", "API Error: 401").
    r"\b(?:401|403)\b[^\n]{0,40}(?:unauthorized|forbidden|invalid|expired|auth)",
    r"(?:status|error)[^\n]{0,10}\b(?:401|403)\b",
    # The structured type Anthropic- and OpenAI-shaped APIs return for a credential. Not
    # `invalid_request_error`: that is also every ordinary refused request.
    r'"type"\s*:\s*"authentication_error"',
    r'"code"\s*:\s*"(?:invalid_api_key|invalid_token|token_expired)"',
    r"auth error code:\s*\w+",
    # Prose the CLIs use when they know it is the credential.
    r"incorrect api key",
    r"invalid api key",
    r"api key is invalid",
    # Google's Gemini API rejecting a key: an HTTP 400 whose message says so, and whose details
    # carry the reason API_KEY_INVALID.
    r"api key not valid",
    r"api_key_invalid",
    r"invalid authentication credentials",
    r"please sign in",
    r"not (?:logged|signed) in",
    r"oauth token (?:has been revoked|has expired|is invalid)",
    r"authentication (?:failed|required|error)",
    r"oauth token does not meet scope requirements?",
    r"organization has been disabled",
    # A spent entitlement rather than a rejected credential, deliberately in the same family: the
    # only way forward is different credentials. A plan's usage limit is not here, since signing in
    # again would not lift it.
    r"credit balance is too low",
    r"reached your specified api usage limits",
    r"exceeded your current quota",
    # LiteLLM proxy rejections: the Imbue sign-in routes claude through a proxy with a per-key
    # rolling budget, and exhausting it is the same dead end.
    r"budget has been exceeded",
    r"exceededbudget",
    r"authentication error, invalid proxy server token passed",
)

AUTH_ERROR_PATTERNS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(source, re.IGNORECASE) for source in _AUTH_ERROR_SOURCES
)

# HTTP status -> kind, from the Anthropic API errors reference. 401 is absent: it is auth.
_STATUS_KINDS: Final[dict[int, AIFailureKind]] = {
    400: AIFailureKind.INVALID_REQUEST,
    403: AIFailureKind.PERMISSION,
    404: AIFailureKind.NOT_FOUND,
    413: AIFailureKind.REQUEST_TOO_LARGE,
    429: AIFailureKind.RATE_LIMIT,
    500: AIFailureKind.API_ERROR,
    503: AIFailureKind.OVERLOADED,
    529: AIFailureKind.OVERLOADED,
}

# The ``"type": "<x>_error"`` form a failure text sometimes embeds. ``authentication_error`` is
# absent: it is auth.
_TYPE_KINDS: Final[dict[str, AIFailureKind]] = {
    "invalid_request_error": AIFailureKind.INVALID_REQUEST,
    "permission_error": AIFailureKind.PERMISSION,
    "not_found_error": AIFailureKind.NOT_FOUND,
    "request_too_large": AIFailureKind.REQUEST_TOO_LARGE,
    "rate_limit_error": AIFailureKind.RATE_LIMIT,
    "api_error": AIFailureKind.API_ERROR,
    "overloaded_error": AIFailureKind.OVERLOADED,
}

_PROVIDER_FAULT_KINDS: Final = frozenset(
    {AIFailureKind.API_ERROR, AIFailureKind.OVERLOADED}
)

# The 401 a status-only failure carries for a refused credential.
_UNAUTHORIZED_STATUS: Final = 401

# Anthropic's wording for a conversation too long for the model: the API refuses it as an ordinary
# 400 ("prompt is too long: 214332 tokens > 200000 maximum"), and Claude Code's notice reads
# "Prompt is too long".
_ANTHROPIC_CONTEXT_TOO_LONG_RE: Final = re.compile(
    r"\bprompt is too long\b", re.IGNORECASE
)
# ``API Error: <code> ...``, the form Claude Code writes for a failed request.
_API_ERROR_STATUS_RE: Final = re.compile(r"API Error:\s*(\d{3})\b", re.IGNORECASE)
# pi's bare ``<status> {json}``, anchored to the start: unanchored, any message that quotes a
# status code mid-sentence reads as a failure.
_BARE_STATUS_RE: Final = re.compile(r"^\s*(\d{3})\s*[{\s]", re.IGNORECASE)
_API_ERROR_TYPE_RE: Final = re.compile(r'"type"\s*:\s*"([a-z_]+error)"', re.IGNORECASE)


def is_auth_error_text(text: str) -> bool:
    """Whether ``text`` says the credential is the problem.

    False for an empty string, and for an error that is merely an error: a rate limit, a
    network blip and a model refusal all fail a call, but only this one is fixed by signing in.
    """
    return bool(text) and any(pattern.search(text) for pattern in AUTH_ERROR_PATTERNS)


def classify_api_error(text: str) -> AIFailureKind | None:
    """The API-failure kind ``text`` names by status or error type; ``None`` when it names none, or is auth."""
    if not text or is_auth_error_text(text):
        return None
    status_match = _API_ERROR_STATUS_RE.search(text) or _BARE_STATUS_RE.match(text)
    if status_match is not None:
        status_kind = _STATUS_KINDS.get(int(status_match.group(1)))
        if status_kind is not None:
            return status_kind
    type_match = _API_ERROR_TYPE_RE.search(text)
    if type_match is not None:
        return _TYPE_KINDS.get(type_match.group(1).lower())
    return None


def kind_for_status(status: int | None) -> AIFailureKind | None:
    """The kind an HTTP status a harness recorded as a field names; ``None`` when absent or unnamed.

    Unlike :func:`classify_api_error` it does not screen the auth family, having no text to
    screen it with, so the caller settles that first: 403 is ``PERMISSION`` here and claimed by
    the auth vocabulary too.
    """
    return None if status is None else _STATUS_KINDS.get(status)


def is_anthropic_context_too_long_text(text: str) -> bool:
    """Whether ``text`` is Anthropic, or Claude Code, refusing a conversation too long for the model.

    Only a reader of text that may be Anthropic's calls this, since other providers word it
    differently. It does not screen the auth family, so the caller settles that first.
    """
    return _ANTHROPIC_CONTEXT_TOO_LONG_RE.search(text) is not None


def classify_failure_text(
    text: str, *, status: int | None = None
) -> AIFailureKind | None:
    """The kind of a failure known only by its text and, when there is one, its HTTP status.

    Anthropic refuses a conversation too long for the model as an ordinary 400, so its wording
    is read before the status.
    """
    if status == _UNAUTHORIZED_STATUS or is_auth_error_text(text):
        return AIFailureKind.AUTH
    if is_anthropic_context_too_long_text(text):
        return AIFailureKind.CONTEXT_TOO_LONG
    return kind_for_status(status) or classify_api_error(text)


def is_provider_fault(kind: AIFailureKind | None) -> bool:
    """Whether ``kind`` is the provider's servers failing (a 5xx, an overload) rather than the request."""
    return kind in _PROVIDER_FAULT_KINDS


def provider_call_error(message: str, kind: AIFailureKind | None) -> ProviderCallError:
    """The error a call that failed for ``kind`` raises: the subclass a caller branches on, when there is one."""
    match kind:
        case AIFailureKind.USAGE_LIMIT:
            return ProviderUsageLimitError(message)
        case AIFailureKind.AUTH:
            return ProviderAuthError(message)
        case _:
            return ProviderCallError(message, kind=kind)
