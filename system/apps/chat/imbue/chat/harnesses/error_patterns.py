"""Classify a model API error out of an agent's failure text.

When a request to the model API fails, each harness writes the failure somewhere in its
transcript, in its own surface form:

* claude: a synthetic assistant message, ``API Error: 529 Overloaded``, sometimes carrying
  the raw error JSON.
* pi: an assistant message with empty ``content`` and the whole failure in a sibling
  ``errorMessage`` -- a bare ``"<status> <json>"``, e.g.
  ``400 {"type":"error","error":{"type":"invalid_request_error",...}}``.
* codex: a ``task_complete`` event carrying ``error.message``, usually alongside a structured
  ``codex_error_info`` its parser prefers over this.

The kind set and the provider-fault split are ordinary HTTP semantics, so they are
harness-agnostic; only the surface-form regexes differ, and both live below. The one kind
no status names is the usage limit: a 429 that the provider says is a spent plan rather
than a throttle. Claude and codex say so in a structured field their parsers read; the
others only in their wording, which :func:`is_usage_limit_text` matches.

Auth-family failures are handled by :mod:`auth_errors`, which has its own recovery surface --
so they are deliberately NOT classified here. That is enforced rather than left to the tables:
:func:`classify_api_error` returns ``None`` for anything the auth vocabulary claims, so a
message can never carry both subtexts. Without it the two families overlap by construction --
Anthropic reports exhausted third-party usage as a 400 ``invalid_request_error``, which is in
BOTH this module's type table and the auth one. :func:`kind_for_status` is the exception: it
sees a status and no text, so it leaves that decision to its caller.

The kind set and the provider-fault split are ordinary HTTP semantics, so they
are harness-agnostic; only the two surface-form regexes are Claude-shaped. A
second harness that surfaces provider errors differently classifies them in its
own parser and stamps the same event fields (``is_api_error`` /
``api_error_kind`` / ``is_provider_fault``), which is the shared contract the
frontend reads.
"""

from __future__ import annotations

import re
from typing import Final

from imbue.chat.harnesses.auth_errors import is_auth_error_text

# The account's plan has run out (a 5-hour, weekly or monthly limit, or no usage left), as
# opposed to a transient throttle. Both arrive as a 429, but only this one is cured by moving
# the chat to another provider rather than by waiting a moment, so the frontend offers that.
USAGE_LIMIT_KIND: Final[str] = "usage_limit"

# How the harnesses that state no structured kind word a plan limit, taken from each CLI's own
# source or binary at its pinned version (the codes are the ChatGPT backend's and codex's).
_USAGE_LIMIT_RE = re.compile(
    r"usage_limit_reached|usage_not_included|usage_limit_exceeded"
    r"|hit your (?:chatgpt )?usage limit|usage limit reached|exhausted your quota",
    re.IGNORECASE,
)

# HTTP status -> normalized kind. Sourced from the Anthropic API errors reference
# (platform.claude.com/docs/en/api/errors). 401 is intentionally omitted -- auth is
# handled by auth_errors.py.
_STATUS_KINDS: dict[str, str] = {
    "400": "invalid_request",
    "403": "permission",
    "404": "not_found",
    "413": "request_too_large",
    "429": "rate_limit",
    "500": "api_error",
    "503": "overloaded",
    "529": "overloaded",
}

# The ``"type": "<x>_error"`` form Claude sometimes embeds in the failure text.
# ``authentication_error`` is intentionally absent (handled by auth_errors.py).
_TYPE_KINDS: dict[str, str] = {
    "invalid_request_error": "invalid_request",
    "permission_error": "permission",
    "not_found_error": "not_found",
    "request_too_large": "request_too_large",
    "rate_limit_error": "rate_limit",
    "api_error": "api_error",
    "overloaded_error": "overloaded",
}

# Kinds that mean the model provider's servers failed, not our request -- these
# earn the "not Imbue Studio's fault" note on the frontend.
_PROVIDER_FAULT_KINDS: frozenset[str] = frozenset({"api_error", "overloaded"})

# ``API Error: <code> ...`` -- the surface form Claude Code writes for a failed request.
_API_ERROR_STATUS_RE = re.compile(r"API Error:\s*(\d{3})\b", re.IGNORECASE)
# pi's bare ``<status> {json}``, with no prefix at all. ANCHORED to the start of the string:
# unanchored, any message that happens to quote a status code mid-sentence reads as a failure.
_BARE_STATUS_RE = re.compile(r"^\s*(\d{3})\s*[{\s]", re.IGNORECASE)
# ``"type": "<x>_error"`` -- the embedded raw-error form.
_API_ERROR_TYPE_RE = re.compile(r'"type"\s*:\s*"([a-z_]+error)"', re.IGNORECASE)


def classify_api_error(text: str) -> str | None:
    """Return a normalized API-error kind for ``text``, or ``None`` when it is not
    a recognized model API error.

    Auth errors return ``None`` here on purpose (see the module docstring): the two families
    have different recovery surfaces, and a message carrying both subtexts would offer the
    user two contradictory next steps.
    """
    if not text or is_auth_error_text(text):
        return None
    # Ahead of the status: a plan limit comes as a 429, which the table names a rate limit.
    if is_usage_limit_text(text):
        return USAGE_LIMIT_KIND
    status_match = _API_ERROR_STATUS_RE.search(text) or _BARE_STATUS_RE.match(text)
    if status_match is not None:
        status_kind = _STATUS_KINDS.get(status_match.group(1))
        if status_kind is not None:
            return status_kind
    type_match = _API_ERROR_TYPE_RE.search(text)
    if type_match is not None:
        type_kind = _TYPE_KINDS.get(type_match.group(1).lower())
        if type_kind is not None:
            return type_kind
    return None


def is_usage_limit_text(text: str) -> bool:
    """Whether a harness's failure text says the account's plan has run out."""
    return _USAGE_LIMIT_RE.search(text) is not None


def kind_for_status(status: int | None) -> str | None:
    """Return a normalized API-error kind for an HTTP status a harness recorded as a FIELD,
    or ``None`` when the status is absent or not one we name.

    The counterpart to :func:`classify_api_error` for a harness that states the status
    instead of wording it: a stated status is the same fact without the prose in between,
    and a failure whose wording never mentions a status still has one. Each harness narrows
    its own transcript's value to an ``int`` before calling; this is shared code and should
    not widen for one caller's convenience.

    Unlike that function it does NOT screen the auth family, having no text to screen it
    with, so the caller must settle the auth question first: ``403`` is named here as
    ``permission`` and claimed by the auth vocabulary too.
    """
    if status is None:
        return None
    return _STATUS_KINDS.get(str(status))


def is_provider_fault(kind: str | None) -> bool:
    """True when ``kind`` is a model-provider-side failure (a 5xx / overloaded)
    rather than a client-side one -- the ones that earn the "not Imbue Studio's fault"
    note."""
    return kind in _PROVIDER_FAULT_KINDS
