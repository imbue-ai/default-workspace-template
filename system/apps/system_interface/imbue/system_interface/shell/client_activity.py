"""The append-only client-activity log: which client sent which message, which desktop it switched to, which
windows were opened and closed, which windows a person interacted with, and what was done with the onboarding
surfaces.

Lives at ``<state dir>/events/client_activity/events.jsonl`` with the shapes of desktop contracts.md section 6. An
app posts a ``message`` whenever a user sends one to one of its pages, the shell records a ``desktop_switch`` on every
client report that names a different previous desktop, so an agent can work out which client (and desktop) a request
came from, it records a ``window_opened`` on every open and a ``window_closed`` on every close (an app, never a path
or a title), and it records a ``window_input`` once per client, window and minute in which the window's page reported
keyboard or pointer input (or, for a page that reports none, focus landing in it), which is how use of an app shows
in the log.

A ``message``, a ``window_opened``, a ``window_input`` and a ``window_closed`` each say whether the client they
name is the owner's (``is_owner``), so the owner's use of the workspace can be told from a visitor's.

Every string in an onboarding event (the show-around tour's, the onboarding checklist's, Getting Started's, the AI
provider accounts', an app the user built, the owner's first arrival, and a suggestion of the first conversation) is
a member of a fixed set or a short identifier, never text a person typed, a path, a title, or an account's name.

The log is bounded the way the announcement stream is: past its threshold it is staged aside before a write and
gzipped on a thread of its own, the newest archives kept; the readers read the live stream alone.
"""

import json
import threading
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Final

from app_manifest.primitives import AppName
from event_streams.archive import compress_staged_streams
from event_streams.archive import stage_oversized_stream
from event_streams.archive import staged_streams
from loguru import logger
from onboarding_activity.items import OnboardingItem
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import ValidationError
from workspace_layout.answers import ClientActivitySummary
from workspace_layout.ops import ClientActivityReport
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import FirstChatSuggestionId
from workspace_layout.primitives import ProviderCredentialKind
from workspace_layout.primitives import ProviderLane

from imbue.imbue_common.event_envelope import EventEnvelope
from imbue.imbue_common.event_envelope import EventId
from imbue.imbue_common.event_envelope import EventSource
from imbue.imbue_common.event_envelope import EventType
from imbue.imbue_common.event_envelope import IsoTimestamp
from imbue.imbue_common.logging import format_nanosecond_iso_timestamp
from imbue.imbue_common.logging import generate_log_event_id
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.primitives import GettingStartedActionKind
from imbue.system_interface.shell.primitives import ProviderStepOutcome
from imbue.system_interface.shell.primitives import TourOutcome
from imbue.system_interface.shell.primitives import TourTrigger
from imbue.system_interface.shell.primitives import WindowInputKind
from imbue.system_interface.ws_broadcaster import ConnectionRegistration

CLIENT_ACTIVITY_EVENT_SOURCE: Final[EventSource] = EventSource("client_activity")
MESSAGE_EVENT_TYPE: Final[EventType] = EventType("message")
DESKTOP_SWITCH_EVENT_TYPE: Final[EventType] = EventType("desktop_switch")
WINDOW_OPENED_EVENT_TYPE: Final[EventType] = EventType("window_opened")
WINDOW_INPUT_EVENT_TYPE: Final[EventType] = EventType("window_input")
WINDOW_CLOSED_EVENT_TYPE: Final[EventType] = EventType("window_closed")
TOUR_STARTED_EVENT_TYPE: Final[EventType] = EventType("tour_started")
TOUR_CARD_SHOWN_EVENT_TYPE: Final[EventType] = EventType("tour_card_shown")
TOUR_PAUSED_EVENT_TYPE: Final[EventType] = EventType("tour_paused")
TOUR_ENDED_EVENT_TYPE: Final[EventType] = EventType("tour_ended")
CHECKLIST_ITEM_CLICKED_EVENT_TYPE: Final[EventType] = EventType("checklist_item_clicked")
CHECKLIST_ITEM_DONE_EVENT_TYPE: Final[EventType] = EventType("checklist_item_done")
USER_APP_BUILT_EVENT_TYPE: Final[EventType] = EventType("user_app_built")
OWNER_ARRIVED_EVENT_TYPE: Final[EventType] = EventType("owner_arrived")
FIRST_CHAT_SUGGESTION_CLICKED_EVENT_TYPE: Final[EventType] = EventType("first_chat_suggestion_clicked")
GETTING_STARTED_ACTION_EVENT_TYPE: Final[EventType] = EventType("getting_started_action")
PROVIDER_STEP_SHOWN_EVENT_TYPE: Final[EventType] = EventType("provider_step_shown")
PROVIDER_STEP_DONE_EVENT_TYPE: Final[EventType] = EventType("provider_step_done")
PROVIDER_CONNECTED_EVENT_TYPE: Final[EventType] = EventType("provider_connected")
PROVIDER_DISCONNECTED_EVENT_TYPE: Final[EventType] = EventType("provider_disconnected")

# The app whose checklist the onboarding items are, named on each ``checklist_item_done``.
ONBOARDING_CHECKLIST_APP_NAME: Final[str] = "onboarding-checklist"

# Past this size the stream is staged aside before a write and gzipped off-thread, this many archives kept.
CLIENT_ACTIVITY_ARCHIVE_THRESHOLD_BYTES: Final[int] = 8 * 1024 * 1024
KEPT_CLIENT_ACTIVITY_ARCHIVE_COUNT: Final[int] = 2
# A window's last input minute is remembered this long for the once-per-minute rule, then forgotten.
_WINDOW_INPUT_MEMORY_MINUTES: Final[int] = 2

# Message text is truncated at write time: the log exists to say which client asked, not to
# duplicate the apps' own transcripts.
MESSAGE_TEXT_TRUNCATION_LIMIT: Final[int] = 500
# How many recent messages each client contributes to the ``context`` summary.
RECENT_MESSAGES_PER_CLIENT: Final[int] = 5


class ClientMessageEvent(EventEnvelope):
    """A message a client sent to an app's page."""

    client_id: ClientId = Field(description="The sending client")
    desktop_id: DesktopId = Field(description="The desktop the client was on")
    app: str = Field(description="The app the message went to")
    key: str = Field(
        description="The marker of the page the message went to (a chat id); empty for a page without one"
    )
    text: str = Field(description="The message text, truncated at write time")
    is_text_truncated: bool = Field(description="Whether the text was cut to the limit")
    is_owner: bool | None = Field(
        description="Whether the sender is the workspace's owner, as the app that took the message says; None from "
        "an app that does not say"
    )


class WindowOpenedEvent(EventEnvelope):
    """A window of an app was opened, or an existing one answered to an open (desktop contracts.md section 6)."""

    client_id: str = Field(description="The requesting client; empty for an open with no client to place it for")
    desktop_id: str = Field(description="The desktop the window is on")
    app: str = Field(description="The app whose page the window shows; never the path or the title")
    window_id: str = Field(description="The window")
    is_new: bool = Field(description="Whether the open minted the window, rather than answering an existing one")
    requester: str = Field(
        description="The op requester's spelling (an app, or app:marker) when an op opened it; empty for a client's own"
    )
    is_owner: bool | None = Field(
        description="Whether the client is the owner's; None when the event names no client, or one the shell has "
        "no record of"
    )


class WindowInputEvent(EventEnvelope):
    """A person interacted with a window's page in this minute (desktop contracts.md section 6): which app and
    when, never what was typed or clicked."""

    client_id: str = Field(description="The client whose page reported")
    desktop_id: str = Field(description="The window's desktop, else the client's active one, else empty")
    app: str = Field(description="The app whose page the window shows; never the path or the title")
    window_id: str = Field(description="The window")
    kind: WindowInputKind = Field(description="The page's own report, or focus landing in a page that reports none")
    is_owner: bool | None = Field(
        description="Whether the client is the owner's; None when the event names no client, or one the shell has "
        "no record of"
    )


class WindowClosedEvent(EventEnvelope):
    """A window was closed (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client that asked for the close; empty when no client did")
    desktop_id: str = Field(description="The desktop the window was on")
    app: str = Field(description="The app whose page the window showed; never the path or the title")
    window_id: str = Field(description="The window")
    requester: str = Field(
        description="The op requester's spelling (an app, or app:marker) when an op closed it; empty otherwise"
    )
    is_owner: bool | None = Field(
        description="Whether the client is the owner's; None when the event names no client, or one the shell has "
        "no record of"
    )


class TourStartedEvent(EventEnvelope):
    """The first card of a run of the show-around tour was shown (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client the tour runs on")
    trigger: TourTrigger = Field(description="What began the run")
    card_id: str = Field(description="The card the run began at")


class TourCardShownEvent(EventEnvelope):
    """A card of the show-around tour was shown, the first of a run included (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client the tour runs on")
    card_id: str = Field(description="The card shown")
    card_index: int = Field(description="The card's position among the tour's cards, from 0")
    card_count: int = Field(description="How many cards the tour has")


class TourPausedEvent(EventEnvelope):
    """The show-around tour's pause notice was acknowledged (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client the tour runs on")
    card_id: str = Field(description="The card that was up when the tour paused")
    resume_card_id: str = Field(description="The card the tour resumes at")


class TourEndedEvent(EventEnvelope):
    """A run of the show-around tour ended on a person's press (desktop contracts.md section 6); a run a reload
    cut off writes none."""

    client_id: str = Field(description="The client the tour ran on")
    outcome: TourOutcome = Field(description="Done on the last card, or Exit walkthrough")
    card_id: str = Field(description="The last card shown")
    card_index: int = Field(description="That card's position among the tour's cards, from 0")
    card_count: int = Field(description="How many cards the tour has")


class ChecklistItemClickedEvent(EventEnvelope):
    """An entry of the onboarding checklist was clicked (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client whose page reported")
    app: str = Field(description="The app whose page reported the click")
    item_id: OnboardingItem = Field(description="The entry clicked")
    is_done: bool = Field(description="Whether the entry was done when it was clicked")


class ChecklistItemDoneEvent(EventEnvelope):
    """An onboarding item became done (desktop contracts.md section 6): written once per item, the first time the
    shell finds it done."""

    client_id: str = Field(description="Always empty: the fact is the workspace's, not a client's")
    app: str = Field(description="The app whose checklist holds the item")
    item_id: OnboardingItem = Field(description="The item that is done")


class UserAppBuiltEvent(EventEnvelope):
    """An app the user built was registered (desktop contracts.md section 6): written once per app, the first time
    the shell finds it in the registry as an app a person can open."""

    app: AppName = Field(description="The app's name")


class OwnerArrivedEvent(EventEnvelope):
    """The workspace's owner arrived for the first time (desktop contracts.md section 6): written once, on the
    first load of the shell's page by a client of the owner's."""

    client_id: str = Field(description="The owner's client that arrived")


class GettingStartedActionEvent(EventEnvelope):
    """A tile or a catalog entry of the Getting Started page was used (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client whose page reported")
    app: str = Field(description="The app whose page reported the action")
    action_kind: GettingStartedActionKind = Field(description="Which part of the page was used")
    action_key: str = Field(
        description="The tile's key, or the catalog's own id of the template or app; never the search or the prompt"
    )


class ProviderStepShownEvent(EventEnvelope):
    """The first run's provider page was shown to the owner (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client the page was shown on; empty when the page named none")
    connected_account_count: int = Field(description="How many provider accounts were connected then")


class ProviderStepDoneEvent(EventEnvelope):
    """The first run's provider page was left (desktop contracts.md section 6)."""

    client_id: str = Field(description="The client the page was left on; empty when the page named none")
    outcome: ProviderStepOutcome = Field(description="Whether any provider account was connected then")
    connected_account_count: int = Field(description="How many provider accounts were connected then")


class ProviderConnectedEvent(EventEnvelope):
    """An AI provider's sign-in was committed (desktop contracts.md section 6): the kind of provider, never the
    account."""

    lane: ProviderLane = Field(description="The kind of provider signed in to")
    is_new_account: bool = Field(description="Whether the sign-in added an account, rather than repeating one")
    account_count: int = Field(description="How many accounts are connected after it")
    account_seq: int = Field(
        description="The account's number among its lane's accounts (from 1); 0 from a chat app that does not say"
    )
    credential_kind: ProviderCredentialKind = Field(description="The kind of credential the sign-in stored")


class ProviderDisconnectedEvent(EventEnvelope):
    """A connected AI provider account was removed (desktop contracts.md section 6): the kind of provider, never
    the account."""

    lane: ProviderLane = Field(description="The kind of provider the account was of")
    account_count: int = Field(description="How many accounts are left")
    account_seq: int = Field(
        description="The account's number among its lane's accounts (from 1); 0 from a chat app that does not say"
    )
    credential_kind: ProviderCredentialKind = Field(description="The kind of credential the account held")


class FirstChatSuggestionClickedEvent(EventEnvelope):
    """A suggestion of the workspace's first conversation was picked (desktop contracts.md section 6): which one,
    by its id, never its words."""

    client_id: str = Field(description="The client the pick came from; empty when the sender named none")
    suggestion_id: FirstChatSuggestionId = Field(description="The suggestion picked")
    is_owner: bool | None = Field(
        description="Whether the sender is the workspace's owner, as the app that took the pick says; None from an "
        "app that does not say"
    )


class DesktopSwitchEvent(EventEnvelope):
    """A client changed its active desktop (desktop contracts.md section 6)."""

    client_id: str = Field(description="The switching client")
    from_desktop_id: str = Field(description="The desktop left ('' when unknown)")
    to_desktop_id: str = Field(description="The desktop entered")


def _now_iso() -> IsoTimestamp:
    return _iso(datetime.now(timezone.utc))


def _iso(moment: datetime) -> IsoTimestamp:
    return IsoTimestamp(format_nanosecond_iso_timestamp(moment))


@pure
def _minute_of(moment: datetime) -> int:
    """The UTC minute ``moment`` falls in, as whole minutes since the epoch."""
    return int(moment.timestamp()) // 60


def _new_event_id() -> EventId:
    return EventId(generate_log_event_id())


@pure
def truncate_message_text(text: str) -> tuple[str, bool]:
    if len(text) <= MESSAGE_TEXT_TRUNCATION_LIMIT:
        return text, False
    return text[:MESSAGE_TEXT_TRUNCATION_LIMIT], True


class ClientActivityLog(MutableModel):
    """Appends to and reads the client-activity event file."""

    events_path: Path = Field(frozen=True, description="The events.jsonl file")
    archive_threshold_bytes: int = Field(
        default=CLIENT_ACTIVITY_ARCHIVE_THRESHOLD_BYTES,
        frozen=True,
        description="The size past which the stream is staged aside before a write",
    )
    _append_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _archive_thread: threading.Thread | None = PrivateAttr(default=None)
    _last_input_minute_by_client_window: dict[tuple[str, str], int] = PrivateAttr(default_factory=dict)

    def _append(self, event: EventEnvelope) -> None:
        with self._append_lock:
            self._append_locked(event)

    def _append_locked(self, event: EventEnvelope) -> None:
        """Append one event; the caller holds the append lock. A stream past the threshold is staged aside first,
        and whatever is staged (this write's, or a stopped shell's) is compressed on a thread of its own. Appends
        come from request threads, so one archive thread runs at a time: a stream staged while it runs is found by
        the first append after it finishes."""
        path = self.events_path
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if stage_oversized_stream(path, self.archive_threshold_bytes):
                logger.info("Moved the oversized client-activity log {} aside for archiving", path)
        except OSError as e:
            logger.opt(exception=e).warning("Failed to check the client-activity log {} for archiving", path)
        with path.open("a", encoding="utf-8") as event_file:
            event_file.write(event.model_dump_json() + "\n")
        is_archiving = self._archive_thread is not None and self._archive_thread.is_alive()
        if not is_archiving and staged_streams(path):
            self._archive_thread = threading.Thread(
                target=self._compress_staged_streams, daemon=True, name="client-activity-archive"
            )
            self._archive_thread.start()

    def _compress_staged_streams(self) -> None:
        try:
            compress_staged_streams(self.events_path, KEPT_CLIENT_ACTIVITY_ARCHIVE_COUNT)
        except OSError as e:
            logger.opt(exception=e).warning(
                "Failed to archive the staged client-activity log beside {}", self.events_path
            )

    def append_message(self, report: ClientActivityReport) -> None:
        truncated, is_truncated = truncate_message_text(report.text)
        self._append(
            ClientMessageEvent(
                timestamp=_now_iso(),
                type=MESSAGE_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=report.client_id,
                desktop_id=report.desktop_id,
                app=report.app,
                key=report.key,
                text=truncated,
                is_text_truncated=is_truncated,
                is_owner=report.is_owner,
            )
        )

    def append_desktop_switch(self, client_id: str, from_desktop_id: str, to_desktop_id: str) -> None:
        self._append(
            DesktopSwitchEvent(
                timestamp=_now_iso(),
                type=DESKTOP_SWITCH_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                from_desktop_id=from_desktop_id,
                to_desktop_id=to_desktop_id,
            )
        )

    def append_window_opened(
        self,
        client_id: str,
        desktop_id: str,
        app: str,
        window_id: str,
        is_new: bool,
        requester: str,
        is_owner: bool | None,
    ) -> None:
        self._append(
            WindowOpenedEvent(
                timestamp=_now_iso(),
                type=WINDOW_OPENED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                desktop_id=desktop_id,
                app=app,
                window_id=window_id,
                is_new=is_new,
                requester=requester,
                is_owner=is_owner,
            )
        )

    def append_window_input(
        self,
        client_id: str,
        desktop_id: str,
        app: str,
        window_id: str,
        kind: WindowInputKind,
        now: datetime,
        is_owner: bool | None,
    ) -> bool:
        """Record input in a window once per client, window and minute of ``now``; answers whether a line was
        written (a second report of the window inside the minute writes nothing, whatever its kind). A write that
        fails is not remembered, so the next report inside the minute tries again."""
        minute = _minute_of(now)
        key = (client_id, window_id)
        with self._append_lock:
            remembered = self._last_input_minute_by_client_window
            if remembered.get(key) == minute:
                return False
            for stale_key in [
                k for k, last_minute in remembered.items() if last_minute <= minute - _WINDOW_INPUT_MEMORY_MINUTES
            ]:
                del remembered[stale_key]
            self._append_locked(
                WindowInputEvent(
                    timestamp=_iso(now),
                    type=WINDOW_INPUT_EVENT_TYPE,
                    event_id=_new_event_id(),
                    source=CLIENT_ACTIVITY_EVENT_SOURCE,
                    client_id=client_id,
                    desktop_id=desktop_id,
                    app=app,
                    window_id=window_id,
                    kind=kind,
                    is_owner=is_owner,
                )
            )
            remembered[key] = minute
        return True

    def append_window_closed(
        self, client_id: str, desktop_id: str, app: str, window_id: str, requester: str, is_owner: bool | None
    ) -> None:
        self._append(
            WindowClosedEvent(
                timestamp=_now_iso(),
                type=WINDOW_CLOSED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                desktop_id=desktop_id,
                app=app,
                window_id=window_id,
                requester=requester,
                is_owner=is_owner,
            )
        )

    def append_tour_started(self, client_id: str, trigger: TourTrigger, card_id: str) -> None:
        self._append(
            TourStartedEvent(
                timestamp=_now_iso(),
                type=TOUR_STARTED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                trigger=trigger,
                card_id=card_id,
            )
        )

    def append_tour_card_shown(self, client_id: str, card_id: str, card_index: int, card_count: int) -> None:
        self._append(
            TourCardShownEvent(
                timestamp=_now_iso(),
                type=TOUR_CARD_SHOWN_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                card_id=card_id,
                card_index=card_index,
                card_count=card_count,
            )
        )

    def append_tour_paused(self, client_id: str, card_id: str, resume_card_id: str) -> None:
        self._append(
            TourPausedEvent(
                timestamp=_now_iso(),
                type=TOUR_PAUSED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                card_id=card_id,
                resume_card_id=resume_card_id,
            )
        )

    def append_tour_ended(
        self, client_id: str, outcome: TourOutcome, card_id: str, card_index: int, card_count: int
    ) -> None:
        self._append(
            TourEndedEvent(
                timestamp=_now_iso(),
                type=TOUR_ENDED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                outcome=outcome,
                card_id=card_id,
                card_index=card_index,
                card_count=card_count,
            )
        )

    def append_checklist_item_clicked(self, client_id: str, app: str, item_id: OnboardingItem, is_done: bool) -> None:
        self._append(
            ChecklistItemClickedEvent(
                timestamp=_now_iso(),
                type=CHECKLIST_ITEM_CLICKED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                app=app,
                item_id=item_id,
                is_done=is_done,
            )
        )

    def append_checklist_item_done(self, item_id: OnboardingItem) -> None:
        self._append(
            ChecklistItemDoneEvent(
                timestamp=_now_iso(),
                type=CHECKLIST_ITEM_DONE_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id="",
                app=ONBOARDING_CHECKLIST_APP_NAME,
                item_id=item_id,
            )
        )

    def append_user_app_built(self, app: AppName) -> None:
        self._append(
            UserAppBuiltEvent(
                timestamp=_now_iso(),
                type=USER_APP_BUILT_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                app=app,
            )
        )

    def append_owner_arrived(self, client_id: str) -> None:
        self._append(
            OwnerArrivedEvent(
                timestamp=_now_iso(),
                type=OWNER_ARRIVED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
            )
        )

    def append_getting_started_action(
        self, client_id: str, app: str, action_kind: GettingStartedActionKind, action_key: str
    ) -> None:
        self._append(
            GettingStartedActionEvent(
                timestamp=_now_iso(),
                type=GETTING_STARTED_ACTION_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                app=app,
                action_kind=action_kind,
                action_key=action_key,
            )
        )

    def append_first_chat_suggestion_clicked(
        self, client_id: str, suggestion_id: FirstChatSuggestionId, is_owner: bool | None
    ) -> None:
        self._append(
            FirstChatSuggestionClickedEvent(
                timestamp=_now_iso(),
                type=FIRST_CHAT_SUGGESTION_CLICKED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                suggestion_id=suggestion_id,
                is_owner=is_owner,
            )
        )

    def append_provider_step_shown(self, client_id: str, connected_account_count: int) -> None:
        self._append(
            ProviderStepShownEvent(
                timestamp=_now_iso(),
                type=PROVIDER_STEP_SHOWN_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                connected_account_count=connected_account_count,
            )
        )

    def append_provider_step_done(self, client_id: str, connected_account_count: int) -> None:
        """Record the provider page left: connected when any account is, skipped otherwise."""
        self._append(
            ProviderStepDoneEvent(
                timestamp=_now_iso(),
                type=PROVIDER_STEP_DONE_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                client_id=client_id,
                outcome=ProviderStepOutcome.CONNECTED if connected_account_count > 0 else ProviderStepOutcome.SKIPPED,
                connected_account_count=connected_account_count,
            )
        )

    def append_provider_connected(
        self,
        lane: ProviderLane,
        is_new_account: bool,
        account_count: int,
        account_seq: int,
        credential_kind: ProviderCredentialKind,
    ) -> None:
        self._append(
            ProviderConnectedEvent(
                timestamp=_now_iso(),
                type=PROVIDER_CONNECTED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                lane=lane,
                is_new_account=is_new_account,
                account_count=account_count,
                account_seq=account_seq,
                credential_kind=credential_kind,
            )
        )

    def append_provider_disconnected(
        self, lane: ProviderLane, account_count: int, account_seq: int, credential_kind: ProviderCredentialKind
    ) -> None:
        self._append(
            ProviderDisconnectedEvent(
                timestamp=_now_iso(),
                type=PROVIDER_DISCONNECTED_EVENT_TYPE,
                event_id=_new_event_id(),
                source=CLIENT_ACTIVITY_EVENT_SOURCE,
                lane=lane,
                account_count=account_count,
                account_seq=account_seq,
                credential_kind=credential_kind,
            )
        )

    def read_events(self) -> list[dict[str, Any]]:
        """Every parseable event line of the live stream, in file (chronological) order; an archived stream is
        not read."""
        path = self.events_path
        if not path.exists():
            return []
        events: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as e:
                logger.opt(exception=e).warning("Skipped an unparsable client-activity event line")
                continue
            if isinstance(parsed, dict):
                events.append(parsed)
        return events


@pure
def _event_desktop_id(event: dict[str, Any]) -> str | None:
    event_type = event.get("type")
    if event_type == DESKTOP_SWITCH_EVENT_TYPE:
        return str(event.get("to_desktop_id", "")) or None
    if event_type == MESSAGE_EVENT_TYPE:
        return str(event.get("desktop_id", "")) or None
    return None


@pure
def _empty_client_summary(client_id: str) -> dict[str, Any]:
    return {
        "client_id": client_id,
        "active_desktop": None,
        "last_seen": "",
        "is_connected": False,
        "recent_messages": [],
    }


@pure
def summarize_client_activity(
    events: Sequence[dict[str, Any]],
    connected_clients: Sequence[ConnectionRegistration],
) -> list[ClientActivitySummary]:
    """Fold the log into one summary per client, most recently seen first (the ``context`` op).

    Every connected client is listed with its live desktop, whether or not the log holds anything
    for it: a client that has neither messaged nor switched desktops yet has no event, and is
    still the one an agent's op should land on. A pop-out's registration makes its client connected
    but names no desktop, so the client's desktop stays its main window's (or the log's). A client
    whose logged id or desktop is off its rule is left out, with a warning, rather than failing the op.
    """
    summary_by_client_id: dict[str, dict[str, Any]] = {}
    for event in events:
        client_id = str(event.get("client_id", ""))
        if not client_id:
            continue
        summary = summary_by_client_id.setdefault(client_id, _empty_client_summary(client_id))
        summary["last_seen"] = str(event.get("timestamp", ""))
        desktop_id = _event_desktop_id(event)
        if desktop_id is not None:
            summary["active_desktop"] = desktop_id
        if event.get("type") == MESSAGE_EVENT_TYPE:
            summary["recent_messages"].append(
                {
                    "timestamp": str(event.get("timestamp", "")),
                    "app": str(event.get("app", "")),
                    "key": str(event.get("key", "")),
                    "text": str(event.get("text", "")),
                }
            )
            del summary["recent_messages"][:-RECENT_MESSAGES_PER_CLIENT]
    # The live registrations are fresher than the log (and the only record of a client that
    # has logged nothing yet), so they settle the desktop.
    for connected in connected_clients:
        summary = summary_by_client_id.setdefault(connected.client_id, _empty_client_summary(connected.client_id))
        summary["is_connected"] = True
        if not connected.is_pop_out:
            summary["active_desktop"] = connected.active_desktop or None
    summaries: list[ClientActivitySummary] = []
    for summary in sorted(summary_by_client_id.values(), key=lambda summary: summary["last_seen"], reverse=True):
        try:
            summaries.append(ClientActivitySummary.model_validate(summary))
        except ValidationError as e:
            logger.warning("Left client {!r} out of the activity summary: {}", summary["client_id"], e)
    return summaries


@pure
def find_client_id_for_page(events: Sequence[dict[str, Any]], app: str, marker: str) -> str | None:
    """The client that most recently messaged one page (by app and marker), or None: how an agent-initiated op finds its requester."""
    if not marker:
        return None
    for event in reversed(events):
        if event.get("type") == MESSAGE_EVENT_TYPE and event.get("app") == app and event.get("key") == marker:
            client_id = str(event.get("client_id", ""))
            return client_id or None
    return None
