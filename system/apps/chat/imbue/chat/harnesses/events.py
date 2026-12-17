"""The transcript event contract every harness fills.

A harness's watcher and parser turn its own transcript into the events the frontend
renders. Three core types are emitted by every harness with the same fields, so no view
needs to know which harness produced them:

    user_message        a user (or framework-injected) turn
    assistant_message   assistant text plus its tool calls
    tool_result         one tool call's output

Some harnesses record markers that are not messages -- codex writes explicit turn
boundaries to its rollout, claude's transcript has none. Those arrive as a fourth type,
``special``, carrying a ``kind`` drawn from :class:`SpecialEventKind`. Renderers ignore
them; they exist so ``/events`` reflects the true transcript and so activity derivation
has an authoritative signal.

``SpecialEventKind`` is the ONLY list of legal kinds, and each harness declares the subset
it may emit via ``HarnessSpec.special_kinds``. A harness emitting a kind outside its own
declaration is a bug its tests should catch. The frontend mirrors this enum, so an
undeclared kind is a type error there rather than an event silently dropped on the floor.

Event-id rule (the spine): every event's ``event_id`` MUST be derived from the harness's
own STABLE identity -- claude's message UUID, codex's message id / call_id / ``turn_id``,
pi's entry id -- never a physical line/counter position. A stable id
lets the store dedup a re-serialised copy, supersede an updated one in place (rather than
appending a duplicate), and re-materialise a rotated rollout without duplicating; a counter
gives a re-added entry a new id and makes those impossible. A harness synthesises an id from
content only where the source truly carries none, and does so position-independently.
"""

import json
import re
from enum import StrEnum
from typing import Final

from loguru import logger

from imbue.imbue_common.frozen_model import FrozenModel

# The `type` field of the fourth event kind. The three core types are string literals in
# each parser, matching the frontend's discriminated union.
SPECIAL_EVENT_TYPE: Final[str] = "special"

# The wire is PAYLOAD-FREE: events carry identity, prose, labels, and small derived
# stamps -- never raw tool inputs, tool outputs, or thinking. Those stay on disk and are
# served whole, on demand, by the per-event detail endpoint (statelessly re-read; never
# cached backend-side). This is what makes full residency of a whole conversation cheap.
# What the default chat render needs from
# a payload is stamped at parse time instead: the labels (derived from the FULL input),
# ``input_chars`` / ``output_chars`` (so the frontend knows whether there is anything to
# fetch), ``error_snippet`` (a failed call stays glanceable without a fetch), ``tk_stamp``
# and ``tk_command`` (the step progress view's facts), ``permission_request`` and
# ``secret_request`` (the two cards' structured objects), ``has_thinking``, and a tool result's
# ``image_count`` and ``is_generated_image`` (its images are served one at a time by the images
# endpoint, see ``harnesses/event_images``).
MAX_ERROR_SNIPPET_LENGTH: Final[int] = 200
# Ceiling on the resident tk stamp. tk decoration is a handful of short lines per call;
# the cap only guards against pathological output that happens to be full of step-id
# tokens.
MAX_TK_STAMP_LENGTH: Final[int] = 4000


class SpecialEventKind(StrEnum):
    """Every non-message marker any harness may emit.

    Turn boundaries come from codex, which records them in real time: ``task_started``
    when a user turn begins, ``task_complete`` when it ends, and ``turn_aborted`` on a
    user interrupt. Claude's transcript carries no equivalent, so claude declares an
    empty set -- that emptiness is the honest statement, not an omission.
    """

    TURN_STARTED = "turn_started"
    TURN_COMPLETED = "turn_completed"
    TURN_ABORTED = "turn_aborted"


class DisplayKind(StrEnum):
    """How the frontend must render one event -- the DECISION, not the evidence.

    A harness's own markers (claude's ``isMeta``, a tk lifecycle verb, a latchkey host, a
    framework sentinel) are read backend-side and become one of these; the raw markers never
    cross the wire. The frontend maps each kind to its visual (see ``KIND_SPEC`` in
    ``message-kinds.ts``) with zero sniffing of harness data.

    Carried in the optional ``display`` field of ``user_message`` (with ``display_label`` /
    ``display_body`` for the chip title / unwrapped body) and ``tool_call`` (``HIDDEN``,
    ``PERMISSION_REQUEST`` and ``SECRET_REQUEST`` only). Absent = render normally. A sibling of
    :class:`SpecialEventKind`, deliberately not the same enum: ``special`` says an event is
    not a message at all (and renderers ignore it), while ``display`` says how a message
    renders -- a hidden message is still a message and still occupies its ``/events`` slot.
    """

    # No DOM at all (an older chat's /welcome, a model-bar command, a framework-injected line).
    HIDDEN = "hidden"
    # A collapsed chip at the point it arrived; ``display_label`` is its title.
    CHIP = "chip"
    # A ``CHIP`` of the person's own doing rather than the agent's (a bash-mode ``!ls`` and its output): drawn on
    # the person's side of the transcript, outside the agent's turn.
    PERSON_CHIP = "person_chip"
    # Relocated into the preceding Skill tool-call block; ``display_label`` is the skill name.
    SKILL_EXPANSION = "skill_expansion"
    # tool_call only: render the rich permission card instead of a tool row.
    PERMISSION_REQUEST = "permission_request"
    # user_message only: a latchkey verdict -- no row; the ``resolution`` field is written
    # onto the earlier permission card.
    PERMISSION_RESOLUTION = "permission_resolution"
    # tool_call only: render the secret card (password inputs) instead of a tool row.
    SECRET_REQUEST = "secret_request"
    # user_message only: the chat app's stored / declined / superseded notice -- no row; the
    # ``resolution`` field is written onto the earlier secret card. ``display_body`` is the
    # notice alone when a harness flushed background-task reports into the same message.
    SECRET_RESOLUTION = "secret_resolution"
    # A subtle inline status message. Each harness's compacted event ("Context was compacted") is a
    # ``user_message`` of this kind, stamped with ``compaction_cause`` (a ``CompactionCause`` value,
    # or null when unknown; absent on an event older than the compaction status timeout).
    STATUS = "status"
    # A one-line notice on the ASSISTANT rail: a tick (a warning mark when ``resolution`` is
    # ``failed``), a bold lead (``display_label``) and the plain summary (``display_body``), with
    # ``display_details`` behind See details. For a message the agent is told about rather
    # than one the user sent -- a background task finishing.
    NOTICE = "notice"
    # user_message only: a genuine human turn carrying machine context beside the user's words (a
    # seeded chat's first send, which carries the conversation the chat opened on, or background-task
    # reports a harness flushed from its queue into the same turn). The baseline bubble, drawn from
    # ``display_body`` -- the user's own words -- rather than the whole content.
    PROMPT_WITH_CONTEXT = "prompt_with_context"

    @property
    def is_in_turn(self) -> bool:
        """Whether a user message of this kind sits inside the turn it arrives in rather than opening one; the
        frontend's ``KIND_SPEC`` marks the same kinds ``boundary: false``."""
        return self in (DisplayKind.HIDDEN, DisplayKind.SKILL_EXPANSION, DisplayKind.STATUS)


_WHITESPACE_RUN_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
# Where a response body begins in a failure text: a brace that opens a JSON object, not one in prose.
_JSON_BODY_START_RE: Final[re.Pattern[str]] = re.compile(r'\{\s*"')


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


class FailedTurnText(FrozenModel):
    """What an ``assistant_message`` says about its own text when the turn failed, so no page has to read the text.
    Off for a turn that did not fail."""

    # The provider's own message for a failed request, on one line; None when the text carries none.
    api_error_message: str | None


def failed_turn_text(text: str, *, is_api_error: bool) -> FailedTurnText:
    """The :class:`FailedTurnText` of an ``assistant_message`` whose text is ``text``."""
    return FailedTurnText(api_error_message=provider_error_message(text) if is_api_error else None)
