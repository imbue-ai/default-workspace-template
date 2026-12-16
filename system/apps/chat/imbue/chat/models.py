from datetime import datetime
from enum import auto
from pathlib import Path
from typing import Literal
from typing import Self

from chat_background_tasks.markers import TaskSource
from pydantic import Field
from pydantic import SecretStr
from pydantic import model_validator
from workspace_layout.primitives import ParticipantKey
from workspace_layout.roster import RosterParticipant

from imbue.app_sdk.api_schema import ErrorResponse
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import CompactionCause
from imbue.chat.activity_state import RunningToolCall
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.background_tasks import BackgroundTask
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_fast_mode import ChatFastModeState
from imbue.chat.chat_settings import ChatSettings
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.harness_type import DEFAULT_HARNESS
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelChoice
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.limit_retry import ArmedLimitRetry
from imbue.chat.primitives import AGENT_ID_PATTERN
from imbue.chat.primitives import AgentKind
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatKind
from imbue.chat.primitives import ChatStatus
from imbue.chat.primitives import RecurrenceId
from imbue.chat.primitives import SUBAGENT_KEY_SEPARATOR
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurrenceRefusalReason
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import Suggestion
from imbue.chat.suggestions import SuggestionSource
from imbue.chat.suggestions import SuggestionsStatus
from imbue.chat.usage_breakdown import ChatUsageTotals
from imbue.chat.usage_state import AgentUsage
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure


class EmptyFirstChatHandoverError(ValueError):
    """A handover to the workspace's first chat named neither a turn nor a first message."""


class AgentCreationError(ValueError):
    """Raised when agent creation fails due to invalid input."""

    def __init__(self, detail: str, user_facing_message: str | None = None, is_routine: bool = False) -> None:
        super().__init__(detail)
        # The sentence a page shows for this refusal, beside the developer's reason; None where the case has none.
        self.user_facing_message = user_facing_message
        # Whether the refusal is ordinary operation the sentence fully explains, so it owes the person no more help.
        self.is_routine = is_routine


class NoProviderAccountError(AgentCreationError):
    """Raised when a create names no account and none is signed in: the user has to choose a provider first."""

    ...


class SignedOutAccountError(AgentCreationError):
    """Raised when a create names an account that has been signed out since the caller read the account list."""

    ...


class AgentEventsStatus(FrozenModel):
    """Whether the agent-lifecycle event stream is actually feeding this chat instance.

    ``is_stream_healthy`` is deliberately not "can I list agents": the initial discovery
    succeeds just as well while the workspace's observer is down, which would let a chat
    with a frozen agent view pass a probe.
    """

    is_stream_healthy: bool = Field(description="Whether lifecycle events are actually reaching this instance")
    detail: str = Field(description="Human-readable explanation of the current state")


class HealthResponse(FrozenModel):
    """Response from GET /api/health: the probe's answer."""

    status: str = Field(description="'ok' whenever the app answers at all")
    is_frontend_built: bool = Field(description="Whether the built chat page is being served")
    agent_events: AgentEventsStatus = Field(description="Whether agent lifecycle events are reaching this instance")


class OkResponse(FrozenModel):
    """The answer of a route that has nothing to say beyond that it did what was asked."""

    status: str = Field(default="ok", description="'ok'")


class AgentRenameError(ValueError):
    """Raised when an agent cannot be renamed in mngr.

    A chat's name lives on the mngr agent (the true name plus its
    ``display_name`` label), so a rename that cannot reach mngr must stop the
    whole rename rather than leave the workspace showing a name mngr does not
    hold. This is what the rename path turns into an error response.
    """

    ...


class AgentNameConflictError(AgentRenameError, AgentCreationError):
    """Raised when a chosen chat name collides with another agent's.

    Names collide by canonical form -- the same per-host uniqueness rule mngr
    enforces on true names -- and the endpoints answer 409 so the caller can
    retry with a different name.
    """

    ...


class AttachmentError(ValueError):
    """Raised when a chat attachment cannot be stored or located."""

    ...


class AgentListItem(FrozenModel):
    """An agent entry in the agent list response."""

    id: str = Field(description="The agent's unique identifier")
    name: str = Field(description="The agent's human-readable name")
    state: str = Field(description="The agent's lifecycle state")
    chat_id: ChatId = Field(
        description="The chat the agent belongs to: its own id unless it is a later agent of a chat"
    )
    is_busy: bool = Field(
        description=(
            "Whether the agent will resume on its own: it has a turn in flight, or it is its chat's active "
            "agent and the chat has a pending background task"
        )
    )
    background_tasks: tuple[BackgroundTask, ...] = Field(
        description="The chat's pending background tasks, oldest first; empty unless the agent is the chat's active agent"
    )
    kind: AgentKind = Field(
        description="What the agent is: a chat's, a worker, a room's reader, or the services agent"
    )
    title: str = Field(description="The name the user sees: the ``display_name`` label, else the mngr name")
    is_archived: bool = Field(
        description="Whether the agent carries a non-empty ``archived_at`` label: a chat's agent a handoff retired, or "
        "a worker its lead or the user stopped on purpose"
    )
    is_main_chat: bool = Field(description="Whether the agent belongs to the workspace's main chat")
    last_engaged_at: float | None = Field(
        description="Epoch seconds of the latest engagement with the agent's chat (a message to it, a key or pointer "
        "press in its page, a turn starting or ending) or of its process starting, whichever is later; None when "
        "neither is known"
    )


class AgentListResponse(FrozenModel):
    """Response from the /api/agents endpoint."""

    agents: list[AgentListItem] = Field(description="List of discovered agents")


class SendMessageRequest(FrozenModel):
    """Request body for sending a message to a chat."""

    message: str = Field(description="The message text to send")
    message_id: str = Field(
        default="",
        description=(
            "Stable per-message id the sender mints at send time (contract A4), keying the backend "
            "'Sending' record so an interrupt can reconcile this message per id and return it to the "
            "composer if it never committed. '' for legacy callers, which the backend then mints for."
        ),
    )
    is_single_send: bool = Field(
        default=False,
        description=(
            "Whether the user asked for this send from a failure notice, so it goes out once: a send that "
            "comes back unconfirmed is not repeated automatically"
        ),
    )
    client_id: str = Field(default="", description="Per-browser client id of the sender ('' for legacy callers)")
    desktop_id: str = Field(
        default="", description="The id of the desktop the sender was on at send time ('' for legacy callers)"
    )
    is_repeat: bool = Field(
        default=False,
        description=(
            "Whether the page is sending again, under the same message_id, a request that got no answer: it is "
            "then answered as the send it repeats was, a refusal included, and never delivered a second time"
        ),
    )


class MeResponse(FrozenModel):
    """What ``GET /api/me`` answers: the participant key of the requester (the multiplayer spec, section 5.4)."""

    participant: ParticipantKey = Field(
        description="The requester's participant key; ``owner`` on an unshared workspace"
    )


class ParticipantsResponse(FrozenModel):
    """What ``GET /api/participants`` answers: the roster as the shell holds it, pictures reachable from this origin."""

    participants: tuple[RosterParticipant, ...] = Field(description="Everyone who may be here, in roster order")


class SendMessageResponse(FrozenModel):
    """Response from the message endpoint."""

    status: str = Field(
        description=(
            "Status of the send operation: 'ok', 'resent' (delivered by a second send, mngr having been unable to "
            "confirm the first, which may have landed too), 'compaction_requested', or 'withdrawn' (Stop took it "
            "back while the agent was coming up, and nothing was delivered)"
        )
    )


class SetModelChoiceRequest(FrozenModel):
    """Request body for POST /api/chats/{id}/model.

    One shape covering all three axes. ``effort`` is omitted for a model with no
    effort axis, or for a model with a default effort to run at that default, and
    defaults to None; ``fast`` is the intended fast state.
    """

    model_id: str = Field(description="Model id to switch to; must be one of the harness catalog option ids")
    effort: str | None = Field(
        default=None,
        description="Reasoning effort to set; None for a no-effort model, or for a model's default effort",
    )
    fast: bool = Field(default=False, description="Whether fast mode should be on")
    axes: tuple[ModelAxis, ...] = Field(
        default=(),
        description="Which axes this click changed (against the value the user saw); the switch applies only these",
    )


class ModelOptionsResponse(FrozenModel):
    """Response from GET /api/chats/{id}/model-options.

    Two shapes, one per picker kind. A static/catalog-backed harness (claude, pi) returns ``models``
    -- the ids to offer, matched back to the static catalog for labels/efforts (or null = offer the
    whole catalog). A DYNAMIC harness (codex) has no static catalog, so it returns ``options`` --
    the FULL per-agent :class:`ModelOption`s (id, label, per-model efforts, fast support), fetched
    fresh from ``model/list`` on this open. Exactly one of the two is populated for a given harness.
    """

    models: tuple[str, ...] | None = Field(
        default=None,
        description="Model ids to offer in the picker right now, or null to offer the whole catalog",
    )
    options: tuple[ModelOption, ...] | None = Field(
        default=None,
        description="The full per-agent options for a DYNAMIC picker (codex), or null for a static harness",
    )


class PoweredByResponse(FrozenModel):
    """Response from GET /api/chats/{id}/powered-by."""

    label: str = Field(description="The agent harness's verbatim credit text, or '' when that harness shows no credit")


class ChatSettingsResponse(FrozenModel):
    """Response from GET and PUT /api/settings and PUT /api/settings/suggestions: the workspace-wide chat settings
    as they stand."""

    settings: ChatSettings = Field(description="The settings")


class ReplySuggestionSet(FrozenModel):
    """The next-step suggestions offered under one assistant message, as the read route lists them."""

    after_event_id: str = Field(description="The event id of the assistant message the set follows")
    source: SuggestionSource = Field(description="Where the set came from")
    suggestions: tuple[Suggestion, ...] = Field(description="The suggestions, in the order they are drawn")

    @classmethod
    def of(cls, suggestions: ChatSuggestions) -> "ReplySuggestionSet":
        return cls(
            after_event_id=suggestions.after_event_id, source=suggestions.source, suggestions=suggestions.suggestions
        )


class ChatSuggestionsResponse(FrozenModel):
    """Response from GET /api/chats/<chat_id>/suggestions: the next-step suggestions stored for the chat, and
    every set the app remembers for it."""

    status: SuggestionsStatus = Field(
        description="ready when the chat has a stored set, pending while one is being worked out, else none"
    )
    after_event_id: str | None = Field(
        description="The event id of the assistant message the set follows, or the one a pending set is being "
        "worked out for; None when there is no set"
    )
    source: SuggestionSource | None = Field(description="Where the set came from; None when there is no set")
    suggestions: tuple[Suggestion, ...] = Field(description="The suggestions in order; empty when there is no set")
    sets: tuple[ReplySuggestionSet, ...] = Field(
        description="Every set the app remembers for the chat, the stored one included, oldest first: a page draws "
        "the set of a reply that has been answered under that reply"
    )

    @classmethod
    def of(cls, stored: ChatSuggestions | None, remembered: tuple[ChatSuggestions, ...]) -> "ChatSuggestionsResponse":
        """The answer for a chat's stored set, or for a chat that has none, with what is remembered for it."""
        sets = tuple(ReplySuggestionSet.of(suggestions) for suggestions in remembered)
        if stored is None:
            return cls(status=SuggestionsStatus.NONE, after_event_id=None, source=None, suggestions=(), sets=sets)
        return cls(
            status=SuggestionsStatus.READY,
            after_event_id=stored.after_event_id,
            source=stored.source,
            suggestions=stored.suggestions,
            sets=sets,
        )

    @classmethod
    def pending(cls, after_event_id: str, remembered: tuple[ChatSuggestions, ...]) -> "ChatSuggestionsResponse":
        """The answer while a set for the reply ``after_event_id`` is being worked out."""
        return cls(
            status=SuggestionsStatus.PENDING,
            after_event_id=after_event_id,
            source=None,
            suggestions=(),
            sets=tuple(ReplySuggestionSet.of(suggestions) for suggestions in remembered),
        )


class NewChatSuggestionsResponse(FrozenModel):
    """Response from GET /api/suggestions/new-chat: the things to try that are offered to the requester."""

    suggestions: tuple[Suggestion, ...] = Field(
        description="Every onboarding item the owner has not done, in the items' order; empty when every one is "
        "done, and when none is offered to this requester or in this chat"
    )


class FastModeStateResponse(FrozenModel):
    """Response from GET and PUT /api/chats/<chat_id>/fast-mode: the chat's fast mode."""

    state: ChatFastModeState = Field(description="The chat's fast mode")


class AutocompactStateResponse(FrozenModel):
    """Response from GET and PUT /api/chats/<chat_id>/autocompact: the chat's idle compaction setting."""

    state: ChatAutocompactState = Field(description="The chat's idle compaction setting")


class AttachmentUploadResponse(FrozenModel):
    """Response from the chat attachment upload endpoint."""

    path: str = Field(description="Absolute path to the stored upload on the agent VM")
    size: int = Field(description="Size of the stored upload in bytes")


class InterruptAgentRequest(FrozenModel):
    """Optional request body for the /api/chats/{id}/interrupt endpoint."""

    only_if_idle: bool = Field(
        default=False,
        description="Restart only a chat that has ended its turn; a busy one is refused with 409 and what it is doing",
    )
    keep_queue: bool = Field(
        default=False,
        description="Resend the messages queued for the agent as one turn after the restart, instead of dropping them",
    )
    upgrade_agent_files: bool = Field(
        default=False,
        description="Rewrite the agent's mngr-written files with the running mngr (`mngr upgrade`) while it is down "
        "for the restart",
    )


class InterruptAgentResponse(FrozenModel):
    """Response from the /api/chats/{id}/interrupt endpoint."""

    status: str = Field(description="Status of the interrupt operation")


class AgentFilesUpgrade(LowerCaseStrEnum):
    """What an interrupt asked to upgrade the agent's mngr-written files did with them."""

    # Rewritten while the agent was down; it restarted on them.
    UPGRADED = auto()
    # Already what the running mngr writes.
    CURRENT = auto()
    # mngr has no upgrade for the agent's type.
    UNSUPPORTED = auto()
    # The upgrade failed or did not finish; the agent restarted as a plain interrupt restarts it.
    FAILED = auto()


class AgentFilesInterruptResponse(InterruptAgentResponse):
    """Response from the /api/chats/{id}/interrupt endpoint to a request with ``upgrade_agent_files``."""

    agent_files: AgentFilesUpgrade = Field(description="What the restart did with the agent's mngr-written files")
    agent_files_detail: str = Field(description="Why they were left as they were (unsupported, failed); else empty")


class ScreenCaptureResponse(FrozenModel):
    """Response from GET /api/chats/{id}/screen: the agent's terminal pane as text."""

    screen: str | None = Field(description="The pane's visible text (and scrollback when asked); None when it failed")
    error: str | None = Field(default=None, description="Why the capture failed; None when it succeeded")


class ChatWatchersResponse(FrozenModel):
    """Response from GET /api/chats/{id}/watchers."""

    watched_by: tuple[str, ...] = Field(description="The page instances shown and focused on the chat now")


class ChatNotificationRequest(FrozenModel):
    """Request body for POST /api/chats/{id}/notification: the notification the chat just sent the user."""

    message: str = Field(min_length=1, description="What the notification says")
    title: str | None = Field(default=None, description="Its optional title, shown as a prefix on the message")


class DrainToComposerResponse(FrozenModel):
    """Response from POST /api/chats/{id}/drain-to-composer.

    Carries the concatenated queued block the frontend drops into the composer
    (unsent) for the user to edit and send. Empty when the queue was already
    drained by the time the action fired.
    """

    block: str = Field(description="The queued messages as one concatenated block, or '' if the queue was empty")


class ShoulderTapAtomicResponse(FrozenModel):
    """Response from POST /api/chats/{id}/shoulder-tap-atomic.

    ``status`` is ``"tapped"`` when a control line targeting the live open turn was written
    (the patched codex will merge the parked messages into that turn), ``"no_open_turn"``
    when no turn was running, so nothing was interrupted and no control line was written, or
    ``"send_in_flight"`` when a message send held the lock past the bounded wait so nothing was
    written -- a benign no-op (200), never an error, since the availability flag greys the button
    while a send is in flight.

    ``block`` is normally empty. It is non-empty ONLY when a native tap's combined resend failed to
    submit: the parked text is handed back to the composer through this response (in send order),
    the same drain-to-composer hand-off Stop uses, so it is never swallowed (contract A1a).
    """

    status: str = Field(description="'tapped', 'no_open_turn', or 'send_in_flight' (all benign 200 outcomes)")
    block: str = Field(
        default="",
        description="Returned text handed back to the composer when a native tap's resend failed; '' otherwise",
    )


class AgentRestartError(RuntimeError):
    """Raised when the ``mngr start --restart`` a queue action depends on fails."""

    ...


class AgentInterruptError(AgentRestartError):
    """Raised when the key press a stop depends on is refused while the turn runs on; its text is mngr's reason."""

    ...


class AgentDestroyError(RuntimeError):
    """Raised when ``mngr destroy`` refuses or fails for a chat agent."""

    ...


class ChatPartlyDestroyedError(AgentDestroyError):
    """Raised when a chat's agents were destroyed but its folder could not be removed, so its record can bring it back."""

    ...


class ModelApplyError(RuntimeError):
    """A model pick could not be applied to a running agent: the pick was not one of the agent's options, or
    the harness refused the switch. The message is what the user sees."""


class ModelPickRejectedError(ModelApplyError):
    """A model pick that is not one of the agent's options: trying it again cannot help."""


class AgentStopError(RuntimeError):
    """Raised when ``mngr stop`` refuses or fails for a chat agent."""

    ...


class ChatConvergingError(RuntimeError):
    """Raised when a verb is refused because the chat is in the middle of a switch, a handoff or a rebind (a 409)."""

    ...


class HandoffError(ValueError):
    """Raised when a switch (a handoff or a rebind) cannot begin, be cancelled, or be retried as asked (a 400)."""

    def __init__(
        self,
        detail: str,
        user_facing_message: str | None = None,
        kind: str | None = None,
        is_routine: bool = False,
    ) -> None:
        super().__init__(detail)
        # The sentence a page shows for this refusal, beside the developer's reason.
        self.user_facing_message = user_facing_message
        # Whether the refusal is ordinary operation the sentence fully explains, so it owes the person no more help.
        self.is_routine = is_routine
        # Names a refusal a page answers differently from a failure (a cancel with nothing left to cancel).
        self.kind = kind


class DisplayDecisionFields(FrozenModel):
    """The render decision a not-yet-delivered message's text would get as a transcript user_message
    (``harnesses.message_display``), so the page draws it as the row it will become."""

    display: DisplayKind | None = Field(default=None, description="The decision's kind; None for a plain message")
    display_label: str | None = Field(default=None, description="The decision's chip or notice label")
    display_body: str | None = Field(default=None, description="The decision's body, when it is not the text")
    resolution: str | None = Field(default=None, description="The decision's resolution (a notice's ``failed``)")
    display_details: str | None = Field(default=None, description="The decision's text behind See details")


class MessageAuthorFields(FrozenModel):
    """The author a not-yet-delivered message's turn will be stamped with (``authors.py``), so the page draws it under
    its sender."""

    author: ParticipantKey | None = Field(
        default=None, description="Who sent it; None for an unattributed message, which is the owner's"
    )
    author_name: str | None = Field(default=None, description="What the sender was called when they sent it")


class QueuedMessageState(DisplayDecisionFields, MessageAuthorFields):
    """One currently-queued message on the per-agent WebSocket state.

    The harness-agnostic wire shape of a queued message: the frontend renders the
    queued group from a full snapshot of these, minted by the harness's queue
    populator (see ``harnesses.queued_set``).
    """

    queued_id: str = Field(description="Stable id the populator minted; keys the rendered bubble")
    content: str = Field(description="The text as the agent was handed it: a non-owner's carries their author prefix")
    timestamp: str = Field(description="Enqueue timestamp (ISO string from the harness ledger)")
    is_sending: bool = Field(
        default=False,
        description=(
            "True while this chip is a message the backend is actively delivering (a codex "
            "shoulder-tap's interrupt+resend, Fix 3; or a Claude message still queued when the reply "
            "landed, which Claude picks up after its end-of-turn hooks): it stays continuously "
            "visible but is rendered as an ordinary sent message rather than as a plain queued "
            "chip, so it never blinks out (contract A1a). "
            "False for an ordinary parked queue chip."
        ),
    )


class AgentStateItem(FrozenModel):
    """One tracked mngr agent: the agent-level record a chat's snapshot is built from."""

    id: str = Field(description="The agent's unique identifier")
    name: str = Field(description="The agent's human-readable name")
    state: str = Field(description="The agent's lifecycle state")
    labels: dict[str, str] = Field(description="Agent labels (e.g., user_created, display_name, account)")
    work_dir: str | None = Field(description="The agent's working directory path")
    harness: HarnessType = Field(
        default=DEFAULT_HARNESS,
        description=(
            "The agent's harness, narrowed from mngr's ``AgentDetails.type`` in "
            "``agent_discovery``. Drives activity derivation and caption routing."
        ),
    )
    activity_state: ActivityState | None = Field(
        default=None,
        description=(
            "Per-agent chat activity state value (THINKING / TOOL_RUNNING / "
            "COMPACTING / IDLE), or None when no activity tracking is available "
            "for this agent."
        ),
    )
    running_tool_call: RunningToolCall | None = Field(
        default=None,
        description="The tool call the agent is running while ``activity_state`` is TOOL_RUNNING; None otherwise",
    )
    is_turn_closing: bool = Field(
        default=False,
        description=(
            "Whether the transcript has ended the agent's turn while its harness still marks one open (its "
            "turn-end hooks are running, and may yet record a background task): busy and working, with no activity"
        ),
    )
    model_choice: ModelChoice | None = Field(
        default=None,
        description=(
            "The agent's live model/effort/fast selection plus the catalog option "
            "it matched, or None when no model resolution is available for this "
            "agent. Twin of ``activity_state``; drives the composer's model bar."
        ),
    )
    usage: AgentUsage | None = Field(
        default=None,
        description=(
            "The agent's plan limits, this chat's share of them, a pace forecast and its token totals, "
            "derived from the harness's ``usage_state.json``; None when the harness reports none "
            "(the composer's usage meter is hidden). Derived like ``model_choice``."
        ),
    )
    usage_totals: ChatUsageTotals | None = Field(
        default=None,
        description=(
            "The running usage totals of the chat this agent is the live agent of (whole chat, each agent, each "
            "helper), kept as its events arrive; None until its chat's figures are known."
        ),
    )
    queued_messages: tuple[QueuedMessageState, ...] = Field(
        default=(),
        description=(
            "Full snapshot of the messages currently parked in the agent's harness "
            "queue, in enqueue order. Empty when nothing is queued (or the harness "
            "has no queue populator). A sibling of ``activity_state``: ephemeral "
            "live state pushed on the agents WebSocket, replaced wholesale each push."
        ),
    )


class HandoffFailedStep(LowerCaseStrEnum):
    """Which step of a switch left it in the failed phase: what the failed page names and what a retry reruns."""

    # The successor's ``mngr create`` (a handoff) or the agent's restart (a rebind).
    START = auto()
    # The agent the chat continues on is up (a handoff's successor, a rebind's restarted agent), but the model the
    # user picked for it could not be applied.
    MODEL = auto()


class ModelPick(FrozenModel):
    """A model, effort, and fast-mode selection made for an agent that does not run yet: the successor a
    handoff creates, the agent a rebind restarts, or a new chat. Validated against the agent's option set once
    it runs, exactly as the model bar's own pick is (``validate_model_pick``)."""

    model_id: str = Field(description="Model id to run on; must be one of the harness's option ids")
    effort: str | None = Field(
        default=None,
        description="Reasoning effort; None for a model with no effort axis, or for a model's default effort",
    )
    fast: bool = Field(default=False, description="Whether fast mode should be on")


class HandoffPhase(LowerCaseStrEnum):
    """Where a chat that is moving to another agent or account stands (``null`` on the wire while it is not).

    A handoff runs draining, summarizing, switching; a rebind runs draining, restarting. Both
    end in failed when the agent the chat continues on (the successor, or the rebound one)
    cannot be started.
    """

    DRAINING = auto()
    SUMMARIZING = auto()
    SWITCHING = auto()
    RESTARTING = auto()
    FAILED = auto()


class TransitionKind(LowerCaseStrEnum):
    """What a converging chat is doing: moving to another harness, or changing account in place."""

    HANDOFF = auto()
    REBIND = auto()


class SummaryOutcome(LowerCaseStrEnum):
    """How the summarizing phase of a handoff ended."""

    # A fresh summary already existed, so none was requested.
    REUSED = auto()
    # The retiring agent wrote one on request.
    WRITTEN = auto()
    # No summary: the request failed, the turn ended without a file, the wait ran out, or the
    # agent was gone.
    MISSING = auto()
    # None was asked for: the retiring agent never received a user turn, so there was nothing to
    # summarize and the successor starts fresh, with no handoff prompt either.
    SKIPPED = auto()


class HeldSendOrigin(LowerCaseStrEnum):
    """Who sent a message the chat app held while converging."""

    # A chat page (the send named its client).
    CLIENT = auto()
    # An in-workspace sender through ``system/scripts/message_chat.py``, or any other caller.
    SCRIPT = auto()


class HeldSend(FrozenModel):
    """One message the chat app accepted while converging and will deliver once the switch is done."""

    message_id: str = Field(description="The sender's stable send-time id (contract A4)")
    text: str = Field(description="The message, verbatim")
    origin: HeldSendOrigin = Field(description="Who sent it")
    received_at: datetime = Field(description="When the chat app accepted it")


class HeldSendSnapshot(DisplayDecisionFields, MessageAuthorFields):
    """One message the chat app holds while the chat converges or is still being created, as the chat pages draw it."""

    message_id: str = Field(description="The sender's stable send-time id, which the page's own bubble carries too")
    text: str = Field(description="The message's words, without the author prefix a non-owner's send carries")
    is_delivered: bool = Field(
        default=False,
        description=(
            "Whether the switch has delivered it, so its turn may already be in the transcript or the agent's queue; "
            "False while it is still held"
        ),
    )


class HandoffState(FrozenModel):
    """The in-progress switch a chat snapshot carries while the chat is converging: a handoff or a rebind."""

    kind: TransitionKind = Field(description="A handoff (another harness) or a rebind (another account, same agent)")
    phase: HandoffPhase = Field(description="Which step of the switch the chat is in")
    started_at: datetime = Field(
        description=(
            "When the switch was confirmed, so the page can tell this switch's summary request in the "
            "transcript from an earlier one that was called off"
        )
    )
    target_lane: str = Field(description="The lane the chat is moving to")
    target_account_id: str = Field(description="The account the chat is moving to")
    target_harness: HarnessType = Field(description="The harness the chat is moving to, for the page's phase text")
    target_label: str = Field(
        description="What the phase text names the destination by: the harness for a handoff, the account for a rebind"
    )
    held_sends: tuple[HeldSendSnapshot, ...] = Field(
        default=(),
        description=(
            "The messages sent during the switch, the confirming message first, those the switch has already "
            "delivered included until it is done, so a page (a reloaded one too) keeps showing them until they "
            "land in the transcript"
        ),
    )
    model_pick: ModelPick | None = Field(
        default=None,
        description=(
            "The model the chat runs on once the switch lands, applied on the far side of the restart or the "
            "create; None when none was picked. Read by a page with no armed switch of its own to name it (one "
            "reloaded mid-switch), since the pushed live choice cannot carry it until the harness has taken it"
        ),
    )
    error: str | None = Field(default=None, description="Why the switch failed, in the failed phase")
    failed_step: HandoffFailedStep | None = Field(
        default=None, description="Which step failed, in the failed phase: the agent's start, or the model pick"
    )
    is_fresh_start: bool = Field(
        default=False,
        description=(
            "Whether the chat had no user turn to carry over, so the switch only starts it on the target: the page "
            "shows no handoff for it"
        ),
    )
    has_landed: bool = Field(
        default=False,
        description=(
            "Whether a handoff's successor is already the chat's agent, with only the prompt and the held sends "
            "left to deliver: the page then shows the successor as it shows any agent, and an interrupt waits for "
            "the delivery rather than being refused"
        ),
    )


class SwitchChatRequest(SendMessageRequest):
    """Request body for POST /api/chats/{id}/handoff: a send (the first message the chat sends after the
    switch, with the sender's client fields; empty for a switch made with nothing to say yet) plus the
    account the chat moves to and the model it should run on there."""

    account_id: str = Field(
        default="", description="The signed-in account the chat moves to; empty for a switch to a room"
    )
    kind: ChatKind = Field(
        default=ChatKind.AGENT,
        description="What the chat becomes: an agent chat on the account, or a room (the multiplayer spec, section "
        "7.6), which runs on no account",
    )
    model: ModelPick | None = Field(
        default=None,
        description=(
            "The model the chat runs on after the switch, applied before its first message; None for the harness's "
            "default on a handoff, and for the agent's own model on a rebind"
        ),
    )


class SwitchChatResponse(FrozenModel):
    """Response from POST /api/chats/{id}/handoff."""

    status: str = Field(description="'converging' once the switch has begun")
    kind: TransitionKind = Field(description="Whether the target made the switch a handoff or a rebind")
    phase: HandoffPhase = Field(description="The phase the chat is in when the route answers")
    returned_block: str = Field(
        description="The queued text draining took off the agent the chat was on, for the composer ('' for none)"
    )


class HeldSendResponse(FrozenModel):
    """Response from the message route while the chat is converging or still being created: the send is held
    for the agent the chat is waiting on."""

    status: str = Field(description="'held'")
    phase: HandoffPhase | None = Field(description="The phase the chat is in; None for a chat still being created")


class SendFailureResponse(ErrorResponse):
    """A send the chat could not take, with the kind of failure so the page knows what to offer."""

    kind: str = Field(description="The failure's kind: what trying again can and cannot help with")


class IntakeRetryAdvice(LowerCaseStrEnum):
    """When text the intake refused can be sent again: what a caller with no retry control of its own tells the
    person, since the intake's sentence leaves it out for a caller whose own Try again is beside it."""

    # Sending it again may go through now.
    NOW = auto()
    # The chat app is still starting; sending it again a few seconds from now may go through.
    SOON = auto()


class IntakeRefusalResponse(ErrorResponse):
    """A refused intake (text sent to a chat from outside a chat page), with when sending it again can help."""

    retry_advice: IntakeRetryAdvice | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="When sending the text again can go through (now, or soon once the chat app has started); "
        "absent when sending it again cannot help",
    )


class RenameRefusalResponse(ErrorResponse):
    """A rename the chat would not take, with its kind, so the list can keep the name field open for a taken name."""

    kind: str = Field(description="The refusal's kind")


class ConvergingResponse(ErrorResponse):
    """The 409 a verb answers while the chat converges on a new agent, with the handoff's phase."""

    phase: HandoffPhase = Field(description="The phase the chat is in")


class InterruptBusyResponse(ErrorResponse):
    """The 409 an ``only_if_idle`` interrupt answers for a chat that has not ended its turn."""

    busy_with: str = Field(description="What the chat is in the middle of, in plain words")


class LimitRetryRequest(FrozenModel):
    """Body of PUT /api/chats/{id}/limit-retry."""

    failed_event_id: str = Field(description="The usage-limit failure whose refused messages to send once it resets")


class LimitRetryResponse(FrozenModel):
    """Response from PUT /api/chats/{id}/limit-retry."""

    limit_retry: ArmedLimitRetry = Field(description="The retry now armed")


class HandoffCancelResponse(FrozenModel):
    """Response from POST /api/chats/{id}/handoff/cancel."""

    status: str = Field(description="'cancelled'")
    returned_block: str = Field(description="The message that confirmed the handoff, back for the composer")


class HandoffRetryRequest(FrozenModel):
    """Request body for POST /api/chats/{id}/handoff/retry: run a failed switch's last step again on an account
    (a handoff's create, or a rebind's restart), or again as a room."""

    account_id: str = Field(
        default="", description="The signed-in account to try; may differ from the failed attempt's; empty for a room"
    )
    kind: ChatKind = Field(default=ChatKind.AGENT, description="What to retry as: an agent chat, or a room")


class HandoffRetryResponse(FrozenModel):
    """Response from POST /api/chats/{id}/handoff/retry."""

    status: str = Field(description="'converging' once the retry has begun")
    phase: HandoffPhase = Field(description="The phase the chat is in when the route answers")


class BackgroundTaskSnapshot(FrozenModel):
    """One pending background task as the chat pages show it."""

    id: str = Field(description="The task's id within its source")
    source: TaskSource = Field(description="Who recorded it: run_in_background, or harness (the harness's own)")
    harness: str = Field(description="The harness that recorded a harness task; '' otherwise")
    kind: str = Field(description="The harness's type for a harness task; '' otherwise")
    description: str = Field(description="What the task is, as its writer described it")
    started_at: str = Field(
        description="When the task started (ISO 8601, UTC); for a harness task, when its turn-end hook first "
        "recorded it, at the end of the turn that started it"
    )


class ActiveAgentSnapshot(FrozenModel):
    """The agent-level facts about a chat's active agent that the chat pages render."""

    agent_id: str = Field(description="The active agent's mngr id")
    name: str = Field(description="The active agent's mngr name (the chat's canonical name)")
    harness: HarnessType = Field(description="The harness the active agent runs")
    account_id: str | None = Field(description="The account the active agent is bound to (its ``account`` label)")
    state: str = Field(description="The active agent's mngr lifecycle state")
    activity_state: ActivityState | None = Field(
        description="THINKING / TOOL_RUNNING / COMPACTING / IDLE, or None when untracked; COMPACTING wins over a turn"
    )
    compaction_cause: CompactionCause | None = Field(
        description="Why the agent is compacting while ``activity_state`` is COMPACTING; None otherwise or when unknown"
    )
    running_tool_call: RunningToolCall | None = Field(
        description="The tool call the agent is running while ``activity_state`` is TOOL_RUNNING (the latest call of "
        "its current turn with no result yet, in its own conversation); None otherwise"
    )
    model_choice: ModelChoice | None = Field(description="The live model/effort/fast selection, or None")
    usage: AgentUsage | None = Field(
        default=None, description="The usage meter's figures (plan limits, share, forecast, tokens), or None"
    )
    usage_totals: ChatUsageTotals | None = Field(
        default=None, description="The chat's running usage totals (whole chat, each agent, each helper), or None"
    )
    queued_messages: tuple[QueuedMessageState, ...] = Field(description="The harness queue, in enqueue order")
    shoulder_tap_available: bool = Field(description="Whether something is queued and no send is in flight")
    is_connecting: bool = Field(
        description=(
            "Whether a send is in flight and waiting for the agent to come up: it was stopped, or its "
            "harness had not finished starting. The Connecting sub-state of Sending (contract A1)."
        )
    )
    is_waking_up: bool = Field(
        description=(
            "Whether a connecting send is starting the agent from stopped (a chat left idle long enough "
            "to be stopped), rather than waiting on a harness that is already starting"
        )
    )
    is_resending_after_sign_in: bool = Field(
        description=(
            "Whether the account was signed in again and the chat app is restarting the agent to send it "
            "the message its sign-in failure refused, if any"
        )
    )
    limit_retry: ArmedLimitRetry | None = Field(
        default=None,
        description=(
            "The retry the user armed on this agent's usage-limit failure, which sends the messages the limit refused "
            "once it resets; kept until that send is over. None when none is armed"
        ),
    )
    is_busy: bool = Field(
        description="Whether the agent will resume on its own: a turn is in flight, or a pending background task"
    )
    background_tasks: tuple[BackgroundTaskSnapshot, ...] = Field(
        description="The chat's pending background tasks, oldest first"
    )
    is_interrupted: bool = Field(
        description=(
            "Whether the agent's process died mid-turn and nothing has reached it since: the chat offers to resume "
            "it, and the page never sends that on its own"
        )
    )


class ResentSendSnapshot(FrozenModel):
    """A message delivered by sending it a second time, whose first copy may have landed too."""

    text: str = Field(description="What went to the agent, which its user turn holds")
    sent_after: float = Field(description="Epoch seconds before the send began; an earlier turn is not this message")
    closed_at: float | None = Field(
        description="Epoch seconds the chat's next send began, or None before then: a later copy may be the user's own"
    )


class ChatSnapshot(FrozenModel):
    """One chat as the chat pages see it: what the ``chats_updated`` WebSocket message carries."""

    chat_id: ChatId = Field(description="The chat's id")
    kind: ChatKind = Field(
        description="What the chat is, from the harness its active agent runs: a room, or an agent chat"
    )
    title: str = Field(description="The name the user sees (the ``display_name`` label, else the mngr name)")
    name: str = Field(description="The chat's canonical mngr name")
    project: str | None = Field(description="The project the chat was created in, or None")
    status: ChatStatus = Field(description="The chat's status")
    labels: dict[str, str] = Field(description="The active agent's mngr labels")
    agent_ids: tuple[str, ...] = Field(description="Every agent of the chat, in order; the last is the active one")
    handoff: HandoffState | None = Field(
        description="The in-progress handoff, or None while the chat is not converging"
    )
    active_agent: ActiveAgentSnapshot = Field(description="The agent the chat currently runs on")
    last_messaged_at: float | None = Field(
        description="Epoch seconds of the chat's most recent message from the UI, or None when it has never been messaged",
    )
    last_active_at: float | None = Field(
        description="Epoch seconds of the later of that message and its agent's most recent finished turn, or None when "
        "neither has happened; the chat list orders on it and shows it",
    )
    resent_sends: tuple[ResentSendSnapshot, ...] = Field(
        default=(), description="The chat's recent messages delivered by sending them a second time, oldest first"
    )
    awaiting_chat_ids: tuple[ChatId, ...] = Field(
        default=(),
        description="The chats a mention from this room sent to and has not heard back from: the room's row shows "
        "a working dot while one of them works (the multiplayer spec, section 7.4); empty for an agent chat",
    )
    participants: tuple[ParticipantKey, ...] = Field(
        default=(),
        description="Who has written in the chat (people and visiting agents, never the workspace agent), each "
        "once, in order of first message: what the chat list's row shows when there are two or more (the "
        "multiplayer spec, section 5.4)",
    )


class ChatSegmentInfo(FrozenModel):
    """One agent of a chat as the transcript reads it: which agent, its place, and whether it is the live one."""

    agent: AgentInfo = Field(description="The agent, with its resolved state and config dirs")
    seq: int = Field(ge=1, description="The agent's 1-based position in the chat")
    is_active: bool = Field(description="Whether this is the agent the chat runs on (its segment is the live one)")
    recorded_event_count: int | None = Field(
        description="The segment's main-transcript event count recorded when the agent was archived; None for the live one"
    )
    ended_at: datetime | None = Field(description="When the agent was archived; None for the live one")
    opening_message_id: str | None = Field(
        default=None,
        description="The send-time id of the message the user switched to this agent with, if folded into its prompt",
    )
    opening_message: str | None = Field(default=None, description="That message's text, for the switch marker")
    is_fresh_start: bool = Field(
        default=False, description="Whether the handoff that started this agent asked for no summary (a fresh start)"
    )
    started_at: datetime | None = Field(
        default=None, description="When the agent's entry in the chat's record began; None for a chat with no record"
    )


class ChatListResponse(FrozenModel):
    """Response from GET /api/chats: every chat this app lists, as the pages see it."""

    chats: tuple[ChatSnapshot, ...] = Field(description="One snapshot per listed chat")
    main_chat_id: ChatId | None = Field(
        description="The workspace's main chat (``main_chat.py``), or None while it has no chat to take it"
    )


class CreateChatRequest(FrozenModel):
    """Request body for creating a chat agent. The account decides which harness it runs on."""

    name: str = Field(
        default="",
        description='Display name for the new chat agent; empty mints the first free "Chat N" server-side, '
        "whatever harness the account runs on",
    )
    account_id: str = Field(
        default="",
        description="Signed-in account to bind the chat to; empty picks the most recently used one",
    )
    chat_id: str = Field(
        default="",
        description="A chat minted earlier while nothing was signed in (or one whose create failed) to launch now",
    )
    message: str = Field(
        default="",
        description="The first message the chat sends once it is running; empty sends none "
        "(a chat minted earlier keeps the message it was minted with)",
    )
    labels: dict[str, str] = Field(
        default_factory=dict,
        description="Extra labels for the chat's agent (an ``auto_open`` that surfaces its window, say); "
        "the labels the app sets itself (``APP_OWNED_LABEL_KEYS``: ``user_created``, ``display_name``, "
        "``account``, ``project``, ``chat_id``, ``chat_seq``, ``autocompact``, ``recurrence_id``, "
        "``recurrence_seq``) are refused, and a chat minted earlier keeps the ones it was minted with",
    )
    should_wait: bool = Field(
        default=False,
        description="Answer once the chat's ``mngr create`` has finished, with its failure reason when it "
        "failed, instead of as soon as the create has started",
    )
    model: ModelPick | None = Field(
        default=None,
        description="The model the chat runs on, applied once the agent is up and before its first message; "
        "None for the harness's default",
    )
    project_id: str = Field(
        default="",
        description="The project the chat is started in, recorded as the agent's ``project`` label; empty for none",
    )
    kind: ChatKind = Field(
        default=ChatKind.AGENT,
        description="What to create: an agent chat on the account, or a room (the multiplayer spec, section 7.3), "
        "which runs on no account and takes no model",
    )
    client_id: str = Field(
        default="",
        description="Per-browser client id of the page a person asked for the chat from; empty for a create no "
        "person asked for (a script's), which is never counted as a person starting a chat",
    )


class ContradictoryChatCreationOutcomeError(ValueError):
    """An outcome that says both that the chat was created and that it was not."""


class ChatCreationOutcome(FrozenModel):
    """How a chat's ``mngr create`` ended, for a caller that waited for it."""

    is_created: bool = Field(description="Whether the chat now runs on its agent")
    error: str = Field(default="", description="Why no chat was created, when a reason is known; '' on success")
    is_first_message_delivered: bool = Field(
        default=False,
        description=(
            "Whether the first message of a chat that was created, when it has one, reached its agent: it rode "
            "the create, or the send that followed the create landed"
        ),
    )

    @model_validator(mode="after")
    def _check_only_a_created_chat_took_a_message_and_only_a_failed_create_has_a_reason(self) -> Self:
        if self.is_first_message_delivered and not self.is_created:
            raise ContradictoryChatCreationOutcomeError("a chat that was not created took its first message")
        if self.is_created and self.error:
            raise ContradictoryChatCreationOutcomeError(f"a chat that was created has a failure: {self.error}")
        return self


class ChatAccountBinding(FrozenModel):
    """The harness and the account folder a chat runs (or is about to run) on."""

    harness: HarnessType = Field(description="The chat's harness")
    account_dir: Path = Field(description="The account folder the harness's CLI is scoped to")


class ProvisionalChatPhase(LowerCaseStrEnum):
    """Where a chat that is not an agent yet stands."""

    # A seeded chat (``chat_seed.py``) whose transcript is on the page with a composer: the
    # user's first send launches it on the signed-in account; with nothing signed in, the page
    # asks for a provider in the composer's place, and that sign-in launches it with no message,
    # the first send then carrying the seed (``AgentManager.carry_pending_seed``).
    AWAITING_FIRST_SEND = auto()
    # Its ``mngr create`` is running.
    CREATING = auto()
    # Its ``mngr create`` failed; ``error`` says how, and the page can try again.
    FAILED = auto()


class ProvisionalChat(FrozenModel):
    """A chat the app has minted but whose first agent mngr does not know yet.

    Keyed by its chat id (the id mngr will give its first agent), listed among the chats, and pushed
    to the chat pages as the ``provisional_chat_created`` message in the form ``ProvisionalChatAsShown`` gives it.
    """

    chat_id: ChatId = Field(description="The chat's id, which its first agent will carry")
    name: str = Field(description="The display name minted for it")
    project_id: str = Field(default="", description="The project it was started in, for the agent's label")
    account_id: str = Field(
        default="", description="The account it launches on; empty for a seeded chat before its first send"
    )
    message: str = Field(default="", description="The first message the chat sends once it launches; empty for none")
    labels: dict[str, str] = Field(default_factory=dict, description="The extra labels its create was asked for")
    phase: ProvisionalChatPhase = Field(description="Where the creation stands")
    error: str | None = Field(default=None, description="Why the creation failed, in the failed phase")
    is_seeded: bool = Field(
        default=False,
        description="Whether the chat has a seed segment to show while it is created (``chat_seed.py``)",
    )
    held_sends: tuple[HeldSend, ...] = Field(
        default=(),
        description="Messages sent while the create ran, delivered in order once the chat runs",
    )
    model_pick: ModelPick | None = Field(
        default=None, description="The model chosen for it; None for its harness's default"
    )
    kind: ChatKind = Field(
        default=ChatKind.AGENT,
        description="What it is being created as: an agent's chat, or a room, whose sends are attributed as a room's",
    )


class DiscardedChat(FrozenModel):
    """A chat deleted before its agent landed, as a page that connects soon after is told of it."""

    chat_id: ChatId = Field(description="The deleted chat")
    held_sends: tuple[HeldSendSnapshot, ...] = Field(
        description="The messages it held for its agent, dropped with it, in the order they were held, as the page draws them"
    )


class ProvisionalChatAsShown(FrozenModel):
    """A provisional chat as the pages are sent it (the ``provisional_chat_created`` message)."""

    chat: ProvisionalChat = Field(description="The chat's record, under the name it is shown by")
    held_sends: tuple[HeldSendSnapshot, ...] = Field(
        description="The sends held for it, as the page draws them: the sender's words, and who the sender is"
    )


class ConnectReplay(FrozenModel):
    """What a page that connects is told before the chat list: the provisional chats, then the chats deleted lately."""

    provisional_chats: tuple[ProvisionalChatAsShown, ...] = Field(description="The provisional chats held now")
    discarded_chats: tuple[DiscardedChat, ...] = Field(description="The chats deleted lately, oldest first")


class SetLaunchChoiceRequest(FrozenModel):
    """Request body for POST /api/chats/{id}/launch-choice: the account and model a chat with no agent yet runs on."""

    account_id: str = Field(description="The account it runs on")
    model: ModelPick | None = Field(default=None, description="The model it runs on; None for the harness's default")


class FirstChatHandover(FrozenModel):
    """Request body for POST /api/chats/first-chat-handover: what a program inside the workspace leaves for the
    workspace's first chat."""

    turn_text: str = Field(
        default="", description="One assistant turn, as markdown, shown after the chat's opening turns; empty for none"
    )
    first_message: str = Field(
        default="",
        description="A message the chat sends as the user's own when its first agent launches; sent once; empty "
        "for none",
    )

    @model_validator(mode="after")
    def _require_something_to_hand_over(self) -> "FirstChatHandover":
        if not self.turn_text.strip() and not self.first_message.strip():
            raise EmptyFirstChatHandoverError("A handover to the first chat needs a turn, a first message, or both")
        return self


class FirstChatHandoverOutcome(LowerCaseStrEnum):
    """What became of a handover to the workspace's first chat."""

    # The first chat is open and nobody has sent to it: it has the turn and holds the first message.
    TAKEN = auto()
    # The first chat is still owed: the handover is kept on disk, and the chat is opened on it.
    KEPT = auto()
    # Someone has sent to the first chat, or the workspace has no first-run chat and is owed none: nothing changed.
    NOT_TAKEN = auto()


class FirstChatHandoverResponse(FrozenModel):
    """Response from POST /api/chats/first-chat-handover."""

    outcome: FirstChatHandoverOutcome = Field(description="What became of the handover")
    chat_id: str | None = Field(description="The first chat's id when it took the handover, else None")


class IntakeTarget(LowerCaseStrEnum):
    """How an intake chooses the chat that receives its text (post-launch-paths plan section 3.5)."""

    # A chat created for the text, on the named account or the workspace's default.
    NEW_CHAT = auto()
    # The main chat, else the most recently messaged one, else a new one.
    MAIN_CHAT = auto()
    # The chat the window the text was typed into shows, else the main chat, else the most recently messaged one,
    # else a new one.
    CURRENT_CHAT = auto()
    # The one chat there is, else the chat the user picks from the root's picker, else a new one.
    CHAT_SELECTOR = auto()
    # The chat about an app (the multiplayer spec, section 9.2): the one labelled ``app_chat`` with the app's
    # registered name, else the one titled "<display name> Chat" (by the create's name-conflict rule), made with
    # both on the default account when there is none. With a text (an ask from a page of the app), that chat takes
    # the text as a message and is created with it as its first message when there is none; the ``main_chat`` rules
    # apply when that chat cannot take a message (a room, or a chat that is neither an agent nor becoming one) or
    # cannot be created.
    APP_CHAT = auto()
    # The chat ``chat_id`` names.
    CHAT = auto()
    # The Lounge (the multiplayer spec, section 7.5), made when there is none: what a click on a person in the
    # desktop's tray drafts a mention into.
    LOUNGE = auto()


class IntakeRequest(FrozenModel):
    """The body of ``POST /api/chats/intake``: text entering a chat from outside a chat page.

    The shell posts it for the chat's POST launch paths, with the manifest's presets (``target``,
    ``is_draft``) beside the launcher's text and its envelope (``client_id``, ``desktop_id``,
    ``window_path``), so every value may arrive as a string; pydantic reads ``"true"`` as a bool.
    """

    message: str = Field(default="", description="The text; empty for a new chat that starts with nothing")
    target: IntakeTarget = Field(description="How the receiving chat is chosen")
    chat_id: str = Field(default="", description="The chat, when the target is ``chat``")
    is_draft: bool = Field(
        default=False, description="Put the text in the chat's composer, unsent, instead of sending"
    )
    account_id: str = Field(default="", description="The account a new chat starts on; empty picks the default")
    is_delivery_awaited: bool = Field(
        default=False,
        description="Answer once the harness has accepted (or refused) the send, instead of once the chat is decided",
    )
    client_id: str = Field(default="", description="The client the text came from, for the shell's activity log")
    desktop_id: str = Field(default="", description="The desktop that client was on; both or neither with client_id")
    window_path: str = Field(
        default="", description="The path of the window the text was typed into, which ``current_chat`` reads"
    )
    app: str = Field(default="", description="The registered name of the app an ``app_chat`` intake is about")
    app_display_name: str = Field(
        default="",
        description="The display name of that app, which titles its chat and words the composer's hint",
    )


class IntakeResponse(FrozenModel):
    """The answer of ``POST /api/chats/intake``: the pure page path the shell opens or navigates a window at."""

    path: str = Field(description="``/?chat=<id>``, or with ``&intake=<token>`` (``/?intake=<token>`` for a choice)")


class PendingIntakeView(FrozenModel):
    """The answer of ``GET /api/chats/intakes/<token>``: what the chat root has to do about a held intake."""

    message: str = Field(description="The text")
    is_draft: bool = Field(description="Whether the text is drafted rather than sent")
    needs_pick: bool = Field(description="Whether the root has to offer the picker before the intake can be applied")
    chat_id: str | None = Field(description="The chat the intake resolved to; null for a choice")
    hint: str | None = Field(
        default=None, description="A placeholder for the chat's composer until its next send, focused; null for none"
    )


class IntakeApplyRequest(FrozenModel):
    """The body of ``POST /api/chats/intakes/<token>/apply``."""

    chat_id: str = Field(default="", description="The chat the user picked, for an intake that needed a pick")


class IntakeApplyResponse(FrozenModel):
    """The answer of ``POST /api/chats/intakes/<token>/apply`` (post-launch-paths plan section 3.6.1)."""

    path: str = Field(description="``/?chat=<chat_id>``")
    chat_id: str = Field(description="The receiving chat")
    composer_text: str | None = Field(description="Text for the chat's composer, unsent; null when nothing is drafted")
    first_message: str | None = Field(
        description="The first message of a chat awaiting its first send with no account; the root launches it"
    )
    hint: str | None = Field(
        default=None, description="A placeholder for the chat's composer until its next send, focused; null for none"
    )


class RecurrenceMembership(FrozenModel):
    """The recurrence an agent of a recurring chat belongs to, as its create stamps it on the agent."""

    recurrence_id: RecurrenceId = Field(description="The recurrence's id")
    recurrence_seq: int = Field(ge=1, description="The recurrence's number in its chat")


class CreatedChat(FrozenModel):
    """A freshly-created chat's identity: its id and its name pair."""

    chat_id: ChatId = Field(description="The chat's id (its first agent's id, minted before the create)")
    name: str = Field(description="The chat's true (canonical) name, e.g. 'Chat-2'")
    display_name: str = Field(description="The human-readable display name, e.g. 'Chat 2'")


class CreateChatResponse(FrozenModel):
    """Response from POST /api/chats/create."""

    chat_id: str = Field(description="The chat's id (its first agent's id, minted before the create)")
    name: str = Field(description="The chat's true (canonical) name, e.g. 'Chat-2'")
    display_name: str = Field(description="The human-readable display name, e.g. 'Chat 2'")


class RenameChatRequest(FrozenModel):
    """The body of ``POST /api/chats/<chat_id>/rename``: the name the user typed."""

    title: str = Field(min_length=1, max_length=256, description="The chat's new display name")


class RenameChatResponse(FrozenModel):
    """Response from ``POST /api/chats/<chat_id>/rename``."""

    status: str = Field(description="Always 'ok'")


class DestroyAgentResponse(FrozenModel):
    """Response from the agent destroy endpoint."""

    status: str = Field(description="Result of the destroy operation")


class StartAgentResponse(FrozenModel):
    """Response from the agent start endpoint."""

    status: str = Field(description="Result of the start operation")


class StopAgentResponse(FrozenModel):
    """Response from the agent stop endpoint."""

    status: str = Field(description="Result of the stop operation")


class NewRecurrenceRequest(FrozenModel):
    """The body of ``POST /api/recurring-chats/<key>/recurrences``: every argument of ``newRecurrence`` but the key,
    which the path carries."""

    recipe: RecurrenceRecipe = Field(description="What the recurrence's agent is created from")
    opening_message: str = Field(min_length=1, description="The first message of the recurrence, delivered as written")
    request_id: str = Field(
        min_length=1, description="The caller's id for the call; a repeat of it gets the first answer"
    )
    interrupt: bool = Field(default=False, description="Whether the call may stop a busy recurrence")
    account: str | None = Field(
        default=None, description="The account the recurrence runs on; null for the chat's own account"
    )
    adopt_chat_id: ChatId | None = Field(
        default=None, description="An ordinary chat to enter under the key when the key has no chat; else null"
    )


class StartedRecurrenceResponse(FrozenModel):
    """The answer ``started`` of ``POST /api/recurring-chats/<key>/recurrences``: the chat is on a new recurrence,
    whose agent has taken the opening message."""

    outcome: Literal[RecurrenceOutcome.STARTED] = Field(description="Always started")
    chat_id: ChatId = Field(description="The recurring chat")
    agent_id: str = Field(description="The new recurrence's agent")
    recurrence: int = Field(ge=1, description="The recurrence's number")
    recurrence_id: RecurrenceId = Field(description="The recurrence's id")
    is_chat_created: bool = Field(description="Whether the call created the chat")
    is_busy_replaced: bool = Field(description="Whether the call stopped a busy recurrence")
    opening_event_id: str | None = Field(
        description="The switch event that opens the recurrence, which the chat's transcript holds, or will hold once "
        "the record has moved; null when no agent mngr lists precedes the recurrence's agent: always when the call "
        "created the chat"
    )
    name: str = Field(description="The chat's true (canonical) name")
    display_name: str = Field(description="The chat's human-readable name")


class CurrentRecurrence(FrozenModel):
    """The answer of ``GET /api/recurring-chats/<key>``: the chat the key points at, and its current recurrence."""

    chat_id: ChatId = Field(description="The recurring chat")
    recurrence: int = Field(ge=1, description="The number of the chat's current recurrence")
    recurrence_id: RecurrenceId = Field(description="The id of the chat's current recurrence")


class RecurringChatKeyRemoved(FrozenModel):
    """The answer of ``DELETE /api/recurring-chats/<key>``: the key points at nothing, whether or not it pointed at a
    chat before."""


class InvalidRecurrenceResponse(FrozenModel):
    """The answer of the recurring chats' routes to a request the chat app cannot read at all: a key that does not
    fit, or a body of ``POST /api/recurring-chats/<key>/recurrences`` that does not fit the route's model, names an
    unknown template or a label the chat app owns, or has a title no chat can be named after. Nothing was looked
    at."""

    outcome: Literal["invalid"] = Field(description="Always invalid")
    detail: str = Field(description="What in the request cannot be read")


class RefusedRecurrenceResponse(FrozenModel):
    """The answer ``refused`` of the recurring chats' routes: nothing was touched."""

    outcome: Literal[RecurrenceOutcome.REFUSED] = Field(description="Always refused")
    reason: RecurrenceRefusalReason = Field(description="Why the call was refused, as a code a caller branches on")
    detail: str = Field(description="A sentence for a log")


class ClaudeAuthStatusResponse(FrozenModel):
    """Response from /api/claude-auth/status."""

    logged_in: bool = Field(description="Whether claude is currently authenticated")
    auth_method: str | None = Field(default=None, description="e.g. 'oauth', 'api_key', 'oauth_token'")
    api_provider: str | None = Field(default=None, description="e.g. 'anthropic', 'claudeai', 'firstParty'")
    email: str | None = Field(default=None, description="The authenticated user's email, if any")
    org_id: str | None = Field(default=None, description="Anthropic organization ID, if any")
    org_name: str | None = Field(default=None, description="Anthropic organization name, if any")
    subscription_type: str | None = Field(
        default=None, description="Subscription tier (e.g. 'Max'); absent for token/Console sessions"
    )
    auth_mode: str = Field(
        default="none",
        description="Effective auth mode: 'subscription', 'console', 'imbue', 'api_key', or 'none'. Derived from "
        "the managed settings-env keys when any are present, otherwise folded from `claude auth status`.",
    )
    masked_key_suffix: str | None = Field(
        default=None, description="Last few characters of the managed key/token, for display"
    )
    workspace_id: str | None = Field(
        default=None,
        description=(
            "This workspace's id (its services agent id; the machine's host id as a fallback), "
            "for the desktop app's key-mint page link"
        ),
    )


class ClaudeOAuthLoginStartRequest(FrozenModel):
    """Request body for POST /api/claude-auth/oauth/start."""

    provider: str = Field(description="Which browser sign-in to run: 'claudeai' or 'console'")


class ClaudeSetupTokenStartResponse(FrozenModel):
    """Response from POST /api/claude-auth/setup-token/start."""

    session_id: str = Field(description="Opaque token identifying the in-flight setup-token session")
    oauth_url: str = Field(description="URL the user opens to authorize the login")


class ClaudeSetupTokenPollRequest(FrozenModel):
    """Request body for POST /api/claude-auth/setup-token/poll."""

    session_id: str = Field(description="session_id returned by /setup-token/start")


class ClaudeSetupTokenPollResponse(FrozenModel):
    """Response from POST /api/claude-auth/setup-token/poll."""

    is_complete: bool = Field(description="Whether the token was minted and written")
    status: ClaudeAuthStatusResponse | None = Field(
        default=None, description="Auth status after completion; None while still pending"
    )


class ClaudeSetupTokenSubmitCodeRequest(FrozenModel):
    """Request body for POST /api/claude-auth/setup-token/submit-code."""

    session_id: str = Field(description="session_id returned by /setup-token/start")
    code: str = Field(description="The CODE#STATE the user pasted from the browser")


class ClaudeAuthCredentialsRequest(FrozenModel):
    """Request body for POST /api/claude-auth/submit-credentials.

    `credentials` is env-var-style lines covering the managed auth keys:
    an `ANTHROPIC_API_KEY=...` line (optionally with `ANTHROPIC_BASE_URL=...`
    for the Imbue/LiteLLM case), or a `CLAUDE_CODE_OAUTH_TOKEN=...` line.
    """

    credentials: SecretStr = Field(description="Env-var-style credential lines (KEY=VALUE per line)")


class ClaudeAuthCredentialsResponse(FrozenModel):
    """Response from POST /api/claude-auth/submit-credentials: the account the paste minted."""

    account_id: str = Field(description="The minted account's id")
    display: str = Field(description="The provider noun the account shows as")
    logged_in: bool = Field(description="True: the account exists, which is the signed-in-with-Imbue flag")
    auth_mode: str = Field(description="The auth mode the paste was understood as ('imbue', 'api_key', ...)")


class LatchkeyPermissionInfo(FrozenModel):
    """A grantable permission within a latchkey scope, from the gateway catalog."""

    name: str = Field(description="Permission schema name, e.g. 'slack-read-all'")
    description: str | None = Field(default=None, description="Plain-English summary of the permission")


class LatchkeyScopeInfo(FrozenModel):
    """Display info for a latchkey permission scope, from the gateway catalog.

    Returned by GET /api/latchkey/scopes/{scope}; the frontend uses
    `display_name` to label a permission-request card and the per-permission
    descriptions for hover tooltips.
    """

    scope: str = Field(description="Detent scope schema name, e.g. 'slack-api'")
    display_name: str = Field(description="Human-readable service name, e.g. 'Slack'")
    description: str | None = Field(default=None, description="Plain-English summary of the scope")
    permissions: tuple[LatchkeyPermissionInfo, ...] = Field(
        default=(), description="Permissions grantable under the scope"
    )


class SubagentKey(FrozenModel):
    """The three parts of a subagent view's key, ``<chat-id>.<agent-id>.<session-id>``."""

    chat_id: ChatId = Field(description="The chat the subagent view belongs to")
    agent_id: str = Field(description="The agent whose harness session the subagent is a session of")
    session_id: str = Field(description="The subagent's own session id")


@pure
def parse_subagent_key(key: str) -> SubagentKey | None:
    """The three parts of a subagent key, or None for a key of any other shape (a chat's own key included)."""
    parts = key.split(SUBAGENT_KEY_SEPARATOR)
    if len(parts) != 3:
        return None
    chat_id, agent_id, session_id = parts
    if not AGENT_ID_PATTERN.fullmatch(chat_id) or not AGENT_ID_PATTERN.fullmatch(agent_id) or not session_id:
        return None
    return SubagentKey(chat_id=ChatId(chat_id), agent_id=agent_id, session_id=session_id)
