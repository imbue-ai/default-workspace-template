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
than a throttle. Claude and codex say so in a structured field their parsers read (codex's
falls back to its wording when the field names no kind); the others only in their own
wording. Each harness's parser reads its own wording itself.

Auth-family failures are handled by :mod:`auth_errors`, which has its own recovery surface --
so they are deliberately NOT classified here. That is enforced rather than left to the tables:
:func:`classify_api_error` returns ``None`` for anything the auth vocabulary claims, so a
message can never carry both subtexts. Without it the two families overlap by construction --
Anthropic reports exhausted third-party usage as a 400 ``invalid_request_error``, which is in
BOTH this module's type table and the auth one. :func:`kind_for_status` is the exception: it
sees a status and no text, so it leaves that decision to its caller.

Whether a harness classifies through this module or in its own parser, it stamps the same
event fields (``is_api_error`` / ``api_error_kind`` / ``is_provider_fault``, and
``failed_turn_text_fields``'s two), which is the shared contract the frontend reads.
"""

from __future__ import annotations

import json
import re
from typing import Any
from typing import Final

from loguru import logger

from imbue.chat.harnesses.auth_errors import is_auth_error_text

# The account's plan has run out (a 5-hour, weekly or monthly limit, or no usage left), as
# opposed to a transient throttle. Both arrive as a 429, but only this one is cured by moving
# the chat to another provider rather than by waiting a moment, so the frontend leads with that.
USAGE_LIMIT_KIND: Final[str] = "usage_limit"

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
# say on the frontend that it isn't an Imbue Studio problem.
_PROVIDER_FAULT_KINDS: frozenset[str] = frozenset({"api_error", "overloaded"})

# A conversation too long for the model's context. Anthropic refuses it as an ordinary 400
# ``invalid_request_error`` ("prompt is too long: 214332 tokens > 200000 maximum"), and Claude
# Code's own notice for it reads "Prompt is too long"; telling it apart matters because trying
# again fails the same way, while a new chat or a compaction gets past it.
CONTEXT_TOO_LONG_KIND: Final[str] = "context_too_long"
_CONTEXT_TOO_LONG_RE: Final[re.Pattern[str]] = re.compile(r"\bprompt is too long\b", re.IGNORECASE)

# ``API Error: <code> ...`` -- the surface form Claude Code writes for a failed request.
_API_ERROR_STATUS_RE = re.compile(r"API Error:\s*(\d{3})\b", re.IGNORECASE)
# pi's bare ``<status> {json}``, with no prefix at all. ANCHORED to the start of the string:
# unanchored, any message that happens to quote a status code mid-sentence reads as a failure.
_BARE_STATUS_RE = re.compile(r"^\s*(\d{3})\s*[{\s]", re.IGNORECASE)
# ``"type": "<x>_error"`` -- the embedded raw-error form.
_API_ERROR_TYPE_RE = re.compile(r'"type"\s*:\s*"([a-z_]+error)"', re.IGNORECASE)
# A failure text that is a response body or a status line rather than a sentence written for people: it holds a
# JSON brace, Claude Code's ``API Error:`` lead, a leading status code, or a status named mid-text.
_RAW_FAILURE_TEXT_RE: Final[re.Pattern[str]] = re.compile(
    r"[{}]|\bAPI Error:|^\s*\d{3}\b|\b(?:status|HTTP)\s*\d{3}\b", re.IGNORECASE
)
_WHITESPACE_RUN_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
# Where a response body begins in a failure text: a brace that opens a JSON object, not one in prose.
_JSON_BODY_START_RE: Final[re.Pattern[str]] = re.compile(r'\{\s*"')


def classify_api_error(text: str) -> str | None:
    """Return a normalized API-error kind for ``text``, or ``None`` when it is not
    a recognized model API error.

    Auth errors return ``None`` here on purpose (see the module docstring): the two families
    have different recovery surfaces, and a message carrying both subtexts would offer the
    user two contradictory next steps.
    """
    if not text or is_auth_error_text(text):
        return None
    if is_context_too_long_text(text):
        return CONTEXT_TOO_LONG_KIND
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


def is_context_too_long_text(text: str) -> bool:
    """True when ``text`` is a model refusing a conversation too long for its context."""
    return _CONTEXT_TOO_LONG_RE.search(text) is not None


def is_raw_failure_text(text: str) -> bool:
    """True when a failed turn's ``text`` is a response body or a status line (a 401 body, ``API Error: 500 ...``)
    rather than a sentence the provider wrote for people, so a page keeps it behind "See details"."""
    return _RAW_FAILURE_TEXT_RE.search(text) is not None


def provider_error_message(text: str) -> str | None:
    """The provider's own message out of the response body a failure ``text`` carries, on one line; ``None`` when
    the text carries no JSON body, or one that names no message.

    Reads the shapes providers answer with: Anthropic's and OpenAI's ``{"error": {"message": ...}}``, and a bare
    ``{"message": ...}``.
    """
    body_start = _JSON_BODY_START_RE.search(text)
    if body_start is None:
        return None
    try:
        body, _ = json.JSONDecoder().raw_decode(text, body_start.start())
    except json.JSONDecodeError as e:
        logger.warning("A failed turn's response body could not be read for the provider's message: {}", e)
        return None
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    message = error.get("message") if isinstance(error, dict) else body.get("message")
    if not isinstance(message, str):
        return None
    return _WHITESPACE_RUN_RE.sub(" ", message).strip() or None


def failed_turn_text_fields(text: str, *, is_api_error: bool, is_auth_error: bool) -> dict[str, Any]:
    """What an ``assistant_message`` says about its own text when the turn failed, so no page has to read the text:
    ``api_error_message`` is the provider's own message for a failed request (``None`` when the text carries none),
    and ``is_error_text_raw`` whether the failed turn's text is a response body or a status line rather than a
    sentence for people. Both are off for a turn that did not fail."""
    return {
        "api_error_message": provider_error_message(text) if is_api_error else None,
        "is_error_text_raw": (is_api_error or is_auth_error) and is_raw_failure_text(text),
    }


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
    rather than a client-side one -- the ones the frontend says are not an Imbue Studio
    problem."""
    return kind in _PROVIDER_FAULT_KINDS
