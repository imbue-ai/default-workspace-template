"""Read what a synthetic Claude Code message says went wrong, off the record's own stamp.

Claude Code writes a failed turn as a synthetic assistant message whose text is the error
the user reads, and marks the RECORD with what happened: ``isApiErrorMessage`` (this
message wraps a failed request), ``apiErrorStatus`` (the HTTP status, when there was one),
``error`` (its own normalized kind) and ``apiError``. Which kind those name is
:func:`ai_integration.harnesses.claude.failures.classify_claude_failure`'s call, shared with
the library's ``claude -p`` runner; this module reads the fields off the record and adds what
only the chat shows: when a usage limit lifts.
"""

from datetime import datetime
from datetime import timezone
from typing import Any

from ai_integration.data_types import AIFailureKind
from ai_integration.harnesses.claude.failures import classify_claude_failure

from imbue.imbue_common.frozen_model import FrozenModel


class ErrorNotice(FrozenModel):
    """What one synthetic Claude Code message says went wrong, as the wire's error fields.

    The two families are mutually exclusive: a message offering both a sign-in action and
    an "it's the provider's fault, retry" note would give the user contradictory next steps.
    """

    # The credential is the problem: renders with the sign-in / switch-provider action.
    is_auth_error: bool = False
    # The turn failed against the model API: renders as a failure rather than as prose.
    is_api_error: bool = False
    # Normalized kind, which decides what the failed turn's card says: the provider-fault wording, a usage limit's
    # offer to switch provider, or a conversation too long for the model. None when the failure is real but
    # unclassified, which still renders -- just without a named cause.
    api_error_kind: AIFailureKind | None = None
    # When a usage limit lifts, when Claude Code stated it; None otherwise.
    limit_resets_at: datetime | None = None


_NO_ERROR = ErrorNotice()


def _limit_resets_at(raw: dict[str, Any]) -> datetime | None:
    """When the limit a usage-limit record names lifts, from ``apiErrorParams.rate_limit_info.resetsAt``
    (epoch seconds), or None when the record does not say."""
    params = raw.get("apiErrorParams")
    info = params.get("rate_limit_info") if isinstance(params, dict) else None
    resets_at = info.get("resetsAt") if isinstance(info, dict) else None
    if not isinstance(resets_at, int) or isinstance(resets_at, bool):
        return None
    return datetime.fromtimestamp(resets_at, tz=timezone.utc)


def classify_error_notice(raw: dict[str, Any], text: str) -> ErrorNotice:
    """Classify one synthetic Claude Code message from its record ``raw`` and its ``text``.

    Callers must have established that the message is a framework notice (the synthetic
    model): ``text`` is matched as a fallback, and an agent discussing a credential or
    quoting an error body says these things in ordinary prose.
    """
    # Narrow the stamp fields here, at the boundary with the third-party record, so everything
    # below is typed. ``error`` is read as a lookup key, so a stray list or dict there would raise
    # inside the watcher thread and wedge the read path (see ``_parse_assistant_message`` on the
    # null-message guard).
    raw_kind = raw.get("error")
    raw_status = raw.get("apiErrorStatus")
    raw_api_error = raw.get("apiError")
    kind = classify_claude_failure(
        error_kind=raw_kind if isinstance(raw_kind, str) else "",
        status=raw_status if isinstance(raw_status, int) else None,
        api_error=raw_api_error if isinstance(raw_api_error, str) else None,
        text=text,
    )
    match kind:
        case AIFailureKind.AUTH:
            return ErrorNotice(is_auth_error=True)
        case AIFailureKind.USAGE_LIMIT:
            return ErrorNotice(is_api_error=True, api_error_kind=kind, limit_resets_at=_limit_resets_at(raw))
        case None if raw.get("isApiErrorMessage") is not True:
            return _NO_ERROR
        case _:
            return ErrorNotice(is_api_error=True, api_error_kind=kind)
