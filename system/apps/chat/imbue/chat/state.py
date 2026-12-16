import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
from flask import Flask
from flask import current_app
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr
from workspace_layout.interfaces import ShellLayoutInterface
from workspace_layout.primitives import BubbleKind
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WORKSPACE_AGENT_PARTICIPANT_KEY

from imbue.app_sdk.errors import InvalidIdentityValueError
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_discovery import agent_tmux_session_name
from imbue.chat.agent_manager import AgentManager
from imbue.chat.authors import AUTHOR_FIELD
from imbue.chat.authors import AUTHOR_NAME_FIELD
from imbue.chat.authors import AuthorStore
from imbue.chat.chat_intakes import PendingIntakeStore
from imbue.chat.chat_naming import ChatNamer
from imbue.chat.chat_settings import ChatSettingsStore
from imbue.chat.cloud_connections import ConnectorChoiceStore
from imbue.chat.cloud_connections_bridge import CloudConnectionsChatBridge
from imbue.chat.config import Config
from imbue.chat.event_queues import AgentEventQueues
from imbue.chat.harnesses.auth_flows import AuthFlowService
from imbue.chat.harnesses.claude.auth import ClaudeAuthService
from imbue.chat.harnesses.interrupt import PressChord
from imbue.chat.harnesses.interrupt import RestartProcess
from imbue.chat.harnesses.path_watch import SharedWatchObserver
from imbue.chat.harnesses.registry import build_loader
from imbue.chat.harnesses.registry import build_watcher
from imbue.chat.harnesses.registry import get_harness_spec
from imbue.chat.harnesses.room.transcript import is_workspace_agent_turn
from imbue.chat.harnesses.session_watcher import AgentSessionWatcher
from imbue.chat.harnesses.session_watcher import TranscriptLoader
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.lounge import LoungeKeeper
from imbue.chat.mention_parser import mentioned_people
from imbue.chat.mentions import MentionHandler
from imbue.chat.mentions import MentionStore
from imbue.chat.models import ChatSegmentInfo
from imbue.chat.primitives import ChatId
from imbue.chat.reply_drafts import ReplyDraftPublisher
from imbue.chat.reply_drafts import ReplyDraftReader
from imbue.chat.reply_drafts import capture_tmux_session_pane
from imbue.chat.roster_client import RosterClient
from imbue.chat.secret_requests import SecretRequestChatBridge
from imbue.chat.secret_requests import SecretRequestStore
from imbue.chat.send_ledger import SendLedger
from imbue.chat.suggestion_generation import SuggestionGenerator
from imbue.chat.tray_feed import TrayFeed
from imbue.chat.usage_breakdown import helpers_of
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr.primitives import AgentId

# Key under which the single ChatAppState is stored on ``app.config`` so handlers can fetch it
# via ``get_state()``.
_STATE_CONFIG_KEY = "CHAT_APP_STATE"


class ChatAppStateError(RuntimeError):
    """Raised when the ChatAppState is not attached to a Flask app."""


# The frontend build's output, inside the package: what the chat routes serve in production.
DEFAULT_STATIC_DIRECTORY = Path(__file__).parent / "static"


class _SentInterrupts(MutableModel):
    """Wraps a stop's restart and cancel-chord capabilities, noting whether either actually went out."""

    restart: RestartProcess = Field(frozen=True, description="The restart the caller supplied")
    press_chord: PressChord = Field(frozen=True, description="The native cancel chord, bound to the agent")
    is_any_sent: bool = Field(default=False, description="Whether a restart or a chord actually went out")

    def restart_process(self) -> tuple[bool, str]:
        is_restarted, output = self.restart()
        self.is_any_sent = self.is_any_sent or is_restarted
        return is_restarted, output

    def press_cancel_chord(self) -> bool:
        is_pressed = self.press_chord()
        self.is_any_sent = self.is_any_sent or is_pressed
        return is_pressed


class ChatAppState(MutableModel):
    """Holds every shared service handle and config for one chat app.

    Built once in ``main.build_production_state`` (or by a test) and stored on the Flask
    app; handlers read it via ``get_state()``. Owns the per-agent session-watcher registry,
    the loaders of the archived segments a chat's transcript has been read into, and the
    latchkey catalog cache (all guarded for concurrent access under the threaded WSGI
    server).
    """

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    config: Config
    provider_names: tuple[str, ...] | None
    include_filters: tuple[str, ...]
    exclude_filters: tuple[str, ...]
    agent_manager: AgentManager
    is_secondary: bool = Field(
        default=False,
        description="A second chat beside the live one (a preview): it reports no client activity to the shell, "
        "whose activity log is the live chat's, and answers no secret card, whose answer belongs to the live chat",
    )
    # The workspace-wide chat settings the settings routes read and write; the manager reads
    # the same store at create. In memory unless the composition root points it at the file.
    chat_settings: ChatSettingsStore = Field(default_factory=lambda: ChatSettingsStore(path=None))
    # The intakes held for the chat root to apply (``chat_intakes.py``): drafts, choices, and first messages
    # that need an account; in memory, so a restart drops them.
    pending_intakes: PendingIntakeStore = Field(default_factory=PendingIntakeStore)
    # Each send's answer by its send-time id, so the page can repeat a send it got no answer to.
    send_ledger: SendLedger = Field(default_factory=SendLedger)
    event_queues: AgentEventQueues
    chat_namer: ChatNamer | None = Field(
        default=None,
        description="Names new chats from their first messages; None where chats are not named (a secondary "
        "chat, whose renames would be the live chat's)",
    )
    suggestion_generator: SuggestionGenerator | None = Field(
        default=None,
        description="Works out chats' next-step suggestions as their turns end; None where none are worked out "
        "(a secondary chat, whose chats are the live chat's)",
    )
    claude_auth_service: ClaudeAuthService
    auth_flows: AuthFlowService
    http_client: httpx.Client
    latchkey_http_client: httpx.Client
    shell: ShellLayoutInterface = Field(
        description="The shell's layout, for the routes that put a window on a client's screen and the sends that "
        "report a client's activity; the auto-open reactor is handed the same one"
    )
    authors: AuthorStore = Field(description="Who wrote each message a visitor or a visiting agent sent, per chat")
    roster: RosterClient = Field(description="The shell's roster: names, keys, and handles, cached briefly")
    mentions: MentionStore = Field(description="The mentions each person has not looked at yet (section 7.4)")
    # The secret requests agents file and the env files their answers are written to, and
    # the router's bridge the routes reach the chats through (attached by ``create_application``).
    secret_requests: SecretRequestStore
    secret_request_bridge: SecretRequestChatBridge | None = None
    # The router's bridge the cloud-connection routes reach the chats through (attached by ``create_application``).
    cloud_connections_bridge: CloudConnectionsChatBridge | None = None
    connector_choice: ConnectorChoiceStore = Field(
        default_factory=ConnectorChoiceStore,
        description="What the user chose when asked whether to use their provider account's cloud connections",
    )
    mention_handler: MentionHandler | None = Field(
        default=None,
        description="What a room send's mentions do; attached by ``create_application`` beside the routes",
    )
    tray_feed: TrayFeed | None = Field(
        default=None,
        description="The bubbles and the chats' activity this app tells the shell's tray; None for a secondary chat, "
        "whose sends and chats are a preview's",
    )
    lounge: LoungeKeeper | None = Field(
        default=None,
        description="Makes the Lounge when it is needed; None for a secondary chat, which creates nothing",
    )
    watchers: dict[str, AgentSessionWatcher] = {}
    watch_observer: SharedWatchObserver = Field(
        default_factory=SharedWatchObserver.build,
        description="The one filesystem observer every session watcher watches through, so chats watching the same "
        "directory share its OS watch and threads",
    )
    # The archived segments read so far, by agent id: loaded on the first read that reaches
    # one and dropped with the chat (``stop_and_remove_watcher``, or
    # ``release_unviewed_stopped_transcripts`` for a stopped one), so a chat that is not
    # being read holds none of its history resident.
    loaders: dict[str, TranscriptLoader] = {}
    latchkey_catalog_cache: dict[str, Any] = {}
    static_directory: Path = Field(
        default=DEFAULT_STATIC_DIRECTORY,
        description="The bundle directory the chat routes serve from: the package's own static/ unless the "
        "state is built with another (a test serving a document it wrote)",
    )

    _watchers_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    # Watchers whose start has not returned, by id() (identity, not equality). Stop is not safe
    # beside start, so a release that pops one of these leaves stopping it to the
    # get_or_create_watcher starting it.
    _starting_watchers: dict[int, AgentSessionWatcher] = PrivateAttr(default_factory=dict)
    _latchkey_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    # Lock order: this lock, then the agent manager's lock.
    _stream_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _reply_draft_publisher: ReplyDraftPublisher | None = PrivateAttr(default=None)
    _is_shut_down: bool = PrivateAttr(default=False)

    @property
    def broadcaster(self) -> WebSocketBroadcaster:
        """The one WebSocket broadcaster of the process, as the agent manager holds it."""
        return self.agent_manager.broadcaster

    @property
    def latchkey_lock(self) -> threading.Lock:
        """Serializes concurrent latchkey catalog fetches across request threads."""
        return self._latchkey_lock

    def get_or_create_watcher(self, agent_info: AgentInfo) -> AgentSessionWatcher:
        """Get the existing session watcher for an agent, or create and start one.

        The watcher comes from the harness registry, keyed on the harness resolved once
        at discovery, so neither this method nor the server knows which one it got.

        Guarded by a lock so two concurrent request threads cannot both build a
        watcher for the same agent under the threaded server.
        """
        with self._watchers_lock:
            existing = self.watchers.get(agent_info.id)
            if existing is not None:
                return existing

            def on_events(agent_id: str, events: list[dict[str, Any]]) -> None:
                self.agent_manager.stamp_compaction_events(agent_info, events)
                chat_id = self.agent_manager.chat_id_of_agent(agent_id)
                # The stored events are the same dicts, so the author stamps outlive this broadcast.
                self.authors.stamp_events(chat_id, events)
                self.name_authors(events)
                # The workspace agent posting into a room answers whatever the room asked (section 7.4).
                if any(is_workspace_agent_turn(event) for event in events):
                    self.agent_manager.clear_chat_awaiting(chat_id)
                self.post_agents_room_posts(chat_id, agent_id, events)
                self.agent_manager.report_sign_in_failures(chat_id, events)
                # Deliver-live-only: session events are persisted in JSONL and recoverable
                # via the REST /events endpoint, so nothing is buffered for replay.
                self.stream_agent_events(agent_id, events)
                # Fold the delta into the per-agent activity signals. The tracker is
                # incremental (seeded with the full backlog below), so it only ever
                # needs the newly parsed events.
                self.agent_manager.update_session_events(agent_id, events)

            # The harness was resolved once at discovery; the registry turns it into a
            # watcher, so nothing here knows which harness is running.
            watcher = build_watcher(agent_info, on_events)
            # Bridge the watcher's live queued-message snapshot onto the agents WS
            # state, and register its working->IDLE queue backstop (and the IDLE->working
            # undo of it) with the manager. All are no-ops for a harness without a queue
            # populator. The manager de-dupes/broadcasts, so pushing the full snapshot on
            # each change is cheap.
            watcher.set_queue_snapshot_callback(
                lambda snapshot: self.agent_manager.update_queued_messages(agent_info.id, snapshot)
            )
            watcher.set_finished_tasks_callback(
                lambda task_ids: self.agent_manager.forget_finished_tasks(agent_info.id, agent_info.harness, task_ids)
            )
            watcher.set_watch_observer(self.watch_observer)
            self.agent_manager.register_queue_idle_handler(agent_info.id, watcher.notify_idle)
            self.agent_manager.register_queue_busy_handler(agent_info.id, watcher.notify_busy)
            self.agent_manager.register_main_session_filter(agent_info.id, watcher.is_main_session_event)
            # A harness that holds the queue on its agent's behalf (antigravity) also needs to
            # DELIVER it, which needs the manager's send path and a liveness check. No-op for
            # every other harness, whose queue its own harness consumes.
            watcher.set_flush_hooks(
                # Not sent again when mngr cannot confirm it: the flush sends a block it did not see
                # land again itself, on a later pass and only while no turn is open, so a second send
                # here could type into the turn the first one opened.
                lambda text: isinstance(
                    self.agent_manager.send_message_to_agent(
                        AgentId(agent_info.id), text, is_resent_when_unsure=False
                    ),
                    SendDelivery,
                ),
                lambda: self.agent_manager.is_agent_alive(agent_info.id),
                lambda text, sent_after: self.agent_manager.note_resent_send(agent_info.id, text, sent_after),
            )
            self.watchers[agent_info.id] = watcher
            self._starting_watchers[id(watcher)] = watcher

        # Seed transcript-derived activity signals BEFORE starting the watcher
        # thread (seeding needs no running thread -- ``get_all_events`` reads
        # synchronously). The watcher's priming pass may broadcast a queued
        # snapshot as soon as the thread runs, and the manager's pre-broadcast
        # sweep derives activity from these signals -- an unseeded tracker would
        # derive IDLE for a live mid-turn agent and sweep its genuine queue.
        # Seeding also keeps the indicator from lagging a turn behind on first
        # connect. Done outside the watchers lock to avoid holding it across the
        # agent manager's own lock.
        is_started = False
        try:
            backlog = watcher.get_all_events()
            # A compaction that finished while no watcher ran (a chat nobody had open) ends here.
            self.agent_manager.stamp_compaction_events(agent_info, backlog)
            backlog_chat_id = self.agent_manager.chat_id_of_agent(agent_info.id)
            self.authors.stamp_events(backlog_chat_id, backlog)
            self.name_authors(backlog)
            # The workspace agent's post into a room nobody had open answers whatever the room asked, as a live
            # post does (section 7.4).
            if any(is_workspace_agent_turn(event) for event in backlog):
                self.agent_manager.clear_chat_awaiting(backlog_chat_id)
            self.agent_manager.update_session_events(agent_info.id, backlog)
            watcher.start()
            is_started = True
        finally:
            with self._watchers_lock:
                del self._starting_watchers[id(watcher)]
                is_evicted = self.watchers.get(agent_info.id) is not watcher
                # A watcher whose build raised is dropped, so the next call builds it again rather than getting back
                # one that never started.
                if not is_started and not is_evicted:
                    del self.watchers[agent_info.id]
                    self.agent_manager.unregister_watcher_callbacks(agent_info.id)
            if is_evicted or not is_started:
                watcher.stop()
        return watcher

    def stream_agent_events(self, agent_id: str, events: list[dict[str, Any]]) -> None:
        """Put an agent's events on the streams of the chat whose transcript holds the agent; the successor a switch is
        still making has its events streamed by the switch's publishing (``stream_switch``), after the switch's marker.

        Keyed by chat, so a page's stream follows the chat across a switch rather than the agent it opened on.
        """
        with self._stream_lock:
            chat_id = self.agent_manager.transcript_chat_of_agent(agent_id)
            if chat_id is not None:
                self.event_queues.broadcast_batch(str(chat_id), events)

    def stream_switch(
        self,
        chat_id: ChatId,
        append_successor: Callable[[], object],
        read_from_switch: Callable[[], list[dict[str, Any]]],
    ) -> None:
        """Append a switch's successor to the chat's record, then stream what ``read_from_switch`` reads: with no
        event of the successor's streamed before the append, nor between it and these."""
        with self._stream_lock:
            append_successor()
            self.event_queues.broadcast_batch(str(chat_id), read_from_switch())

    def post_agents_room_posts(self, chat_id: ChatId, agent_id: str, events: list[dict[str, Any]]) -> None:
        """Post every message the workspace agent posts into a room to the tray (the multiplayer spec, section 6.5),
        naming the people it mentions, whose clients raise it as a bubble; a retired agent's late words post none.
        Its turns in an agent chat are not posted: the people there see them, and each text block of a turn arrives
        as an event of its own."""
        if self.tray_feed is None:
            return
        posts = [
            (str(event.get("content", "")).strip(), str(event.get("event_id", "")))
            for event in events
            if is_workspace_agent_turn(event)
        ]
        posts = [(text, event_id) for text, event_id in posts if text]
        if not posts:
            return
        snapshot = self.agent_manager.get_chat_snapshot(str(chat_id))
        if snapshot is None or snapshot.active_agent.agent_id != agent_id:
            return
        for text, event_id in posts:
            targets = self.mention_handler.resolve(text) if self.mention_handler is not None else ()
            self.tray_feed.post_bubble(
                WORKSPACE_AGENT_PARTICIPANT_KEY,
                chat_id,
                snapshot.title,
                text,
                event_id,
                mentioned_people(targets),
                BubbleKind.MESSAGE,
            )

    def name_authors(self, events: list[dict[str, Any]]) -> None:
        """Name, from the roster, the author of every turn whose transcript names its author's key but not what
        they are called (a room's reader records the key alone), in place; a key the roster lacks keeps the key."""
        for event in events:
            author = event.get(AUTHOR_FIELD)
            if not isinstance(author, str) or not author or AUTHOR_NAME_FIELD in event:
                continue
            try:
                key = ParticipantKey(author)
            except InvalidIdentityValueError as e:
                logger.warning("A transcript names an author that is not a participant key; kept as written: {}", e)
                event[AUTHOR_NAME_FIELD] = author
                continue
            entry = self.roster.participant(key)
            event[AUTHOR_NAME_FIELD] = entry.display_name if entry is not None else author

    def has_watcher(self, agent_id: str) -> bool:
        """Whether a session watcher is resident for the agent.

        Reads without the watchers lock (a dict membership test is atomic): the agent manager
        asks this from recomputes that can run while ``get_or_create_watcher`` holds it.
        """
        return agent_id in self.watchers

    def segment_usage_events(
        self, segment: ChatSegmentInfo
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """One agent's main conversation's events and each helper's it started, by session id, for a page reading
        the chat's usage breakdown: the live agent's from its watcher, a finished one's from its loader, kept
        resident like any read of the chat's transcript."""
        reader: TranscriptReader = (
            self.get_or_create_watcher(segment.agent)
            if segment.is_active
            else self.get_or_create_loader(segment.agent)
        )
        return _usage_events_of(reader)

    def finished_segment_usage_events(
        self, segment: ChatSegmentInfo
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """A finished agent's events as ``segment_usage_events`` reads them, for the chat's running totals, which
        count them once (``AgentManager._finished_usage``) whether or not anyone is reading the chat.

        Read through the loader a page already holds resident, else through one built for this read and closed
        after it, so counting a chat's usage never leaves its history in memory.
        """
        resident = self.get_resident_loader(segment.agent.id)
        if resident is not None:
            return _usage_events_of(resident)
        with closing(build_loader(segment.agent)) as loader:
            return _usage_events_of(loader)

    def live_helper_usage_events(self, agent_info: AgentInfo, session_id: str) -> list[dict[str, Any]]:
        """Every event of one helper of a live agent so far: what its chat's running totals fold in once, since the
        live feed carries only what the helper writes from then on."""
        # Never builds a watcher: this is asked from the live feed of one that exists.
        watcher = self.watchers.get(agent_info.id)
        return watcher.get_all_events(session_id=session_id) if watcher is not None else []

    def get_or_create_loader(self, agent_info: AgentInfo) -> TranscriptLoader:
        """The loader over one archived agent's transcript, built on the first read that needs it.

        The read side of the agent's watcher with nothing live: an archived segment of a chat
        is read through this (``chat_transcript.py``). Cached beside the watchers, under the
        same lock, and dropped with the chat by ``stop_and_remove_watcher`` or, for a stopped
        chat, ``release_unviewed_stopped_transcripts``.
        """
        with self._watchers_lock:
            existing = self.loaders.get(agent_info.id)
            if existing is not None:
                return existing
            logger.debug("Loading the archived transcript of agent {}", agent_info.id)
            loader = build_loader(agent_info)
            self.loaders[agent_info.id] = loader
            return loader

    def get_resident_loader(self, agent_id: str) -> TranscriptLoader | None:
        """The loader an earlier read already loaded for one archived agent, or None.

        Never loads one: a chat's transcript hands its resident readers over at build and
        calls ``get_or_create_loader`` only from the first read that reaches into a segment.
        """
        with self._watchers_lock:
            return self.loaders.get(agent_id)

    def start_reply_draft_publisher(self) -> None:
        """Begin streaming the replies agents are writing to the pages showing their chats (``reply_drafts.py``).

        Started by the composition root beside the agent manager; idempotent.
        """
        if self._reply_draft_publisher is None:
            self._reply_draft_publisher = ReplyDraftPublisher(
                list_watched_agents=self.list_watched_agents,
                capture_agent_pane=self.capture_agent_pane,
                read_agent_streamed_reply=self.agent_manager.read_streamed_reply,
                broadcast_to_chat=self.event_queues.broadcast,
            )
        self._reply_draft_publisher.start()

    def list_watched_agents(self) -> list[tuple[str, str, ReplyDraftReader]]:
        """``(chat id, agent id, watcher)`` for every running watcher whose agent's events a chat a user is looking at
        now streams (``stream_agent_events``).

        Looking at means a page streams the chat and a page reports it shown and focused
        (``AgentManager.chat_watchers``): a chat in a hidden or unfocused window, one the chat root
        keeps loaded in the background, and one no page has open are never read.
        """
        watched_chat_ids = {
            chat_id
            for chat_id in self.event_queues.streamed_chat_ids()
            if self.agent_manager.chat_watchers(ChatId(chat_id))
        }
        if not watched_chat_ids:
            return []
        with self._watchers_lock:
            running = [
                (agent_id, watcher)
                for agent_id, watcher in self.watchers.items()
                if id(watcher) not in self._starting_watchers
            ]
        watched: list[tuple[str, str, ReplyDraftReader]] = []
        for agent_id, watcher in running:
            chat_id = self.agent_manager.transcript_chat_of_agent(agent_id)
            if chat_id is not None and str(chat_id) in watched_chat_ids:
                watched.append((str(chat_id), agent_id, watcher))
        return watched

    def capture_agent_pane(self, agent_id: str) -> str | None:
        """The visible terminal pane of an agent, colour codes kept, or None when it cannot be read."""
        agent_info = self.agent_manager.get_agent_info_by_id(agent_id)
        if agent_info is None:
            return None
        return capture_tmux_session_pane(agent_tmux_session_name(agent_info.name))

    def is_main_session_event(self, event: dict[str, Any]) -> bool:
        """Whether a streamed event belongs to its agent's own session rather than a subagent's.

        The agent is the one the event names (a chat's stream carries several agents' events
        across a handoff); an agent with no resident watcher, and a chat-level event such as
        the switch chip, count as main.
        """
        with self._watchers_lock:
            watcher = self.watchers.get(str(event.get("agent_id", "")))
        return watcher is None or watcher.is_main_session_event(event)

    def drain_to_composer(self, agent_info: AgentInfo, restart_process: Callable[[], tuple[bool, str]]) -> str:
        """The stop button's path: interrupt the agent's turn and return its queue as one block.

        Dispatches through the agent's session to the harness's registered interrupt (the
        base restart-drain, or a native override), binding the watcher, the restart the caller
        supplies, the activity settle, and the native cancel chord. Shared by the route and
        the handoff's draining step. The agent's compaction status is cleared when a cancel chord
        or a restart actually ran. Raises ``AgentRestartError`` when the restart fails.
        """
        watcher = self.get_or_create_watcher(agent_info)
        interrupts = _SentInterrupts(
            restart=restart_process,
            press_chord=lambda: self.agent_manager.press_key_chord_on_agent(
                AgentId(agent_info.id), get_harness_spec(agent_info.harness).cancel_chord
            ),
        )
        with self.agent_manager.letting_go_of_unrecorded_sends(agent_info.id):
            block = self.agent_manager.get_or_create_session(agent_info).interrupt_to_composer(
                agent_info,
                watcher,
                interrupts.restart_process,
                lambda: self.agent_manager.reset_activity_state(agent_info.id),
                interrupts.press_cancel_chord,
                lambda: self.agent_manager.is_compaction_in_flight(agent_info),
            )
        if interrupts.is_any_sent:
            self.agent_manager.clear_compaction_after_interrupt(agent_info)
        return block

    def stop_and_remove_watcher(self, agent_id: str) -> None:
        """Evict everything resident for one agent: its watcher (the resident transcript, thread,
        and filesystem watches) and, for an archived member of a chat, its loader.

        The memory half of the chat lifecycle, so a chat that is not running and not being
        viewed holds no chat-backend memory. Cheap no-op when nothing is resident.
        Rebuild-on-demand is `get_or_create_watcher` and `get_or_create_loader`: viewing a
        stopped chat re-reads its transcript from disk transparently.
        """
        self._evict_resident(agent_id, spared_if_streamed=None)

    def release_unviewed_stopped_transcripts(self) -> None:
        """Evict what each stopped chat holds resident, unless a stream of it is open.

        Level-triggered, so it also catches a stopped chat that a read rebuilt after its stop. A
        chat with an open stream keeps its transcript while its viewer reads it, since the stream
        is fed only by the watcher and a reported death can be momentary; the first call after
        the stream closes drops it.
        """
        with self._watchers_lock:
            resident_agent_ids = set(self.watchers) | set(self.loaders)
        for agent_id in resident_agent_ids:
            chat_id = self.agent_manager.chat_id_of_agent(agent_id)
            if self.agent_manager.is_chat_stopped(chat_id):
                self._evict_resident(agent_id, spared_if_streamed=chat_id)

    def _evict_resident(self, agent_id: str, spared_if_streamed: ChatId | None) -> None:
        """Evict one agent's watcher and loader, unless ``spared_if_streamed`` names a chat with an open stream.

        The stream is checked under the lock a watcher build takes, and a stream registers before
        building its watcher, so a stream opening now is either counted here or builds a fresh
        watcher after this pops.

        The watcher is popped under the lock but stopped outside it -- `stop` joins the
        watch thread, and holding the lock across that join would stall every other
        watcher creation for the duration.
        """
        with self._watchers_lock:
            if spared_if_streamed is not None and self.event_queues.has_consumers(str(spared_if_streamed)):
                return
            watcher = self.watchers.pop(agent_id, None)
            loader = self.loaders.pop(agent_id, None)
            is_watcher_starting = id(watcher) in self._starting_watchers
            # Under the lock a watcher build registers under, so this drops the popped watcher's, never a new one's.
            if watcher is not None:
                self.agent_manager.unregister_watcher_callbacks(agent_id)
        if watcher is not None:
            logger.debug("Evicting the session watcher for agent {}", agent_id)
            if not is_watcher_starting:
                watcher.stop()
        if loader is not None:
            logger.debug("Evicting the loaded transcript of agent {}", agent_id)
            loader.close()

    def stop_all_watchers(self) -> None:
        with self._watchers_lock:
            for watcher in self.watchers.values():
                if id(watcher) not in self._starting_watchers:
                    watcher.stop()
            self.watchers.clear()
            for loader in self.loaders.values():
                loader.close()
            self.loaders.clear()

    def shutdown(self) -> None:
        """Tear down every owned resource. Idempotent."""
        if self._is_shut_down:
            return
        self._is_shut_down = True
        if self.chat_namer is not None:
            self.chat_namer.stop()
        if self.suggestion_generator is not None:
            self.suggestion_generator.stop()
        if self._reply_draft_publisher is not None:
            self._reply_draft_publisher.stop()
        if self.lounge is not None:
            self.lounge.stop()
        if self.tray_feed is not None:
            self.tray_feed.shutdown()
        self.event_queues.shutdown()
        self.broadcaster.shutdown()
        self.agent_manager.stop()
        self.stop_all_watchers()
        self.watch_observer.close()
        try:
            self.http_client.close()
        except (httpx.HTTPError, RuntimeError) as e:
            logger.debug("Skipped closing service http client during shutdown: {}", e)
        try:
            self.latchkey_http_client.close()
        except (httpx.HTTPError, RuntimeError) as e:
            logger.debug("Skipped closing latchkey http client during shutdown: {}", e)


def _usage_events_of(reader: TranscriptReader) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """A transcript's main-conversation events, and each helper's its replies started, by session id."""
    main_events = reader.get_all_events()
    return main_events, {
        helper.session_id: reader.get_all_events(session_id=helper.session_id) for helper in helpers_of(main_events)
    }


def attach_state(app: Flask, state: ChatAppState) -> None:
    app.config[_STATE_CONFIG_KEY] = state
    # The chat's running usage totals count each finished agent once, from its transcript.
    state.agent_manager.register_segment_events_loader(
        state.finished_segment_usage_events, state.live_helper_usage_events
    )


def get_state() -> ChatAppState:
    """Return the ChatAppState for the current Flask app."""
    state = current_app.config.get(_STATE_CONFIG_KEY)
    if not isinstance(state, ChatAppState):
        raise ChatAppStateError("ChatAppState is not attached to the current app")
    return state


def state_of(app: Flask) -> ChatAppState:
    """Return the ChatAppState attached to ``app`` without needing an app context."""
    state = app.config.get(_STATE_CONFIG_KEY)
    if not isinstance(state, ChatAppState):
        raise ChatAppStateError("ChatAppState is not attached to the app")
    return state
