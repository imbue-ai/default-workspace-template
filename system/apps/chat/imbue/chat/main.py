import argparse
import atexit
import os
import signal
import threading
from collections.abc import Callable
from collections.abc import Sequence
from concurrent.futures import Executor
from pathlib import Path
from types import FrameType
from typing import Final

import httpx
from agent_memory.folder import MemoryFolder
from agent_memory.paths import paths_from_environment
from app_manifest.primitives import AppUrl
from app_manifest.registry import register_app
from flask import Flask
from latchkey_access.gateway import GatewayAccess
from loguru import logger as _loguru_logger
from workspace_layout.client import DisconnectedShell

from imbue.chat.accounts import AccountError
from imbue.chat.accounts import reconcile
from imbue.chat.accounts import regenerate_create_defaults
from imbue.chat.agent_manager import AgentManager
from imbue.chat.authors import AuthorStore
from imbue.chat.auto_open import AutoOpenLedger
from imbue.chat.auto_open import AutoOpenReactor
from imbue.chat.auto_open import LEDGER_FILENAME
from imbue.chat.background_tasks import BACKGROUND_TASKS_DIRNAME
from imbue.chat.background_tasks import BackgroundTaskReader
from imbue.chat.chat_naming import ChatNamer
from imbue.chat.chat_naming import DaemonThreadExecutor
from imbue.chat.chat_records import CHAT_RECORDS_DIRNAME
from imbue.chat.chat_records import FileChatRecordStore
from imbue.chat.chat_settings import ChatSettingsStore
from imbue.chat.chat_settings import SETTINGS_FILENAME
from imbue.chat.client_activity import report_provider_connected
from imbue.chat.cloud_connections import CONNECTOR_CHOICE_FILENAME
from imbue.chat.cloud_connections import ConnectorChoiceStore
from imbue.chat.cloud_connections import record_connected_in_background
from imbue.chat.config import Config
from imbue.chat.config import load_config
from imbue.chat.event_queues import AgentEventQueues
from imbue.chat.first_boot_welcome import start_opening_welcome_chat_owed_from_first_boot
from imbue.chat.harnesses.auth_flows import AuthFlowService
from imbue.chat.harnesses.auth_flows import reap_orphaned_auth_processes
from imbue.chat.harnesses.binding import ensure_every_account_settings
from imbue.chat.harnesses.claude.auth import ClaudeAuthService
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.registry import build_one_shot_completion
from imbue.chat.lounge import LoungeKeeper
from imbue.chat.main_chat import MAIN_CHAT_FILENAME
from imbue.chat.main_chat import MainChatStore
from imbue.chat.memory_recorder import MemoryRecorder
from imbue.chat.mentions import MENTIONS_DIRNAME
from imbue.chat.mentions import MentionStore
from imbue.chat.message_stamps import MessageStampStore
from imbue.chat.message_stamps import REPLY_STAMPS_FILENAME
from imbue.chat.message_stamps import REPLY_STAMPS_KEY
from imbue.chat.message_stamps import STAMPS_FILENAME
from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.chat.removed_memories import REMOVAL_NOTICE_STAMPS_FILENAME
from imbue.chat.removed_memories import REMOVAL_NOTICE_STAMPS_KEY
from imbue.chat.roster_client import RosterClient
from imbue.chat.secret_requests import DEFAULT_SECRETS_DIRECTORY
from imbue.chat.secret_requests import SECRET_REQUESTS_DIRNAME
from imbue.chat.secret_requests import SecretRequestStore
from imbue.chat.server import create_application
from imbue.chat.server import publish_switch
from imbue.chat.server import read_chat_tail_events
from imbue.chat.shell_client import build_live_chat_shell_client
from imbue.chat.state import ChatAppState
from imbue.chat.state import state_of
from imbue.chat.suggestion_generation import SuggestionGenerator
from imbue.chat.tray_feed import TrayFeed
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.chat.wsgi import make_threaded_server

logger = _loguru_logger

# The chat's manifest, relative to the repo root every supervised program runs from.
# ``test_app_manifests.py`` reads this constant from the source to check the program registers
# with this manifest.
MANIFEST_PATH: Final[Path] = Path("system/apps/chat/app.toml")


def _exit_on_signal(signum: int, frame: FrameType | None) -> None:
    """Turn SIGTERM/SIGINT into a clean exit so the ``atexit`` teardown runs.

    The shutdown itself (broadcaster, watchers, agent manager, http clients) is
    registered via ``atexit`` in ``main``; raising ``SystemExit`` here ensures
    that interpreter-exit path runs instead of the default abrupt termination.
    """
    raise SystemExit(0)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="The chat app")
    parser.add_argument("--provider", action="append", default=[], help="Filter agents by provider name (repeatable)")
    parser.add_argument("--include", action="append", default=[], help="CEL include filter for agents (repeatable)")
    parser.add_argument("--exclude", action="append", default=[], help="CEL exclude filter for agents (repeatable)")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=MANIFEST_PATH,
        help="The app.toml to register with the shell at startup",
    )
    parser.add_argument(
        "--no-register",
        action="store_true",
        help="Skip the registration (a throwaway boot that must not re-point the live chat row)",
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help=(
            "Boot without side effects, for the update apply's pre-flight check: no account "
            "reconciliation (it reaps sign-in processes), no agent manager (no follower of the "
            "agent observer, no sweep, no memory prioritizer), and no registration"
        ),
    )
    parser.add_argument(
        "--secondary",
        action="store_true",
        help=(
            "Boot as a second chat beside the live one (a preview): follows the same agent "
            "observer and reads the live accounts, but reconciles no accounts, writes no memory "
            "scores, runs no automatic compaction, starts or resumes no switch, opens no windows, "
            "reports no client activity to the shell, and registers nothing; point CHAT_DATA_DIR "
            "at a scratch copy so its writes never land in the live data"
        ),
    )
    return parser.parse_args(argv)


def build_production_state(
    config: Config,
    provider_names: tuple[str, ...] | None = None,
    include_filters: tuple[str, ...] = (),
    exclude_filters: tuple[str, ...] = (),
    is_secondary: bool = False,
) -> ChatAppState:
    """Construct the real object graph -- the composition root.

    This is the single place the production collaborators are wired together.
    It builds but does not start the agent manager (``main`` starts it once the
    app is assembled), so it follows no event stream by itself. Tests build a
    ``ChatAppState`` with fakes via ``testing.build_test_state`` instead, except where
    what is under test is this wiring itself (where the chat's data directory lands).

    Everything the chat keeps on disk lands under ``config.chat_data_dir``, so a secondary
    chat pointed at a scratch copy never writes the live chat's data. A secondary also
    opens no windows and marks no chat read: the auto-open ledger, the shell it would drive,
    and the Imbue Studio app's notification feed belong to the live chat.
    """
    broadcaster = WebSocketBroadcaster()
    data_dir = config.chat_data_dir
    # The one client of the shell's layout, shared by the auto-open reactor and the routes; a secondary has none.
    shell = DisconnectedShell() if is_secondary else build_live_chat_shell_client()
    chat_settings = ChatSettingsStore(path=data_dir / SETTINGS_FILENAME)
    chat_records_root = data_dir / CHAT_RECORDS_DIRNAME
    agent_manager = AgentManager.build(
        broadcaster,
        message_stamps=MessageStampStore(path=data_dir / STAMPS_FILENAME),
        reply_stamps=MessageStampStore(path=data_dir / REPLY_STAMPS_FILENAME, key=REPLY_STAMPS_KEY),
        removal_notice_stamps=MessageStampStore(
            path=data_dir / REMOVAL_NOTICE_STAMPS_FILENAME, key=REMOVAL_NOTICE_STAMPS_KEY
        ),
        main_chat=MainChatStore(path=data_dir / MAIN_CHAT_FILENAME),
        # The main chat never sleeps; a secondary's chats are a preview's, so it wakes nothing.
        keeps_main_chat_awake=not is_secondary,
        # The window of a chat the Imbue Studio app starts is opened through the shell, and which chats
        # have had theirs is remembered beside the stamps so a restart never re-pops one.
        auto_open=None
        if is_secondary
        else AutoOpenReactor(ledger=AutoOpenLedger(path=data_dir / LEDGER_FILENAME), shell=shell),
        # Which agents each chat has run on, for the chats that have had a handoff.
        chat_record_store=FileChatRecordStore(root=chat_records_root),
        chat_files_root=chat_records_root,
        chat_settings=chat_settings,
        is_secondary=is_secondary,
        # Reading a chat marks it read in the Imbue Studio app; a secondary's windows are a preview's, not the user's.
        imbue_studio_gateway=None if is_secondary else GatewayAccess.from_environ(os.environ),
        background_tasks=BackgroundTaskReader(root=data_dir / BACKGROUND_TASKS_DIRNAME),
        # Which chat each recurring chat's key names, beside the main chat's pointer.
        recurring_chats_store=FileRecurringChatsStore(path=data_dir / RECURRING_CHATS_FILENAME),
    )
    event_queues = AgentEventQueues()
    # The shell's tray hears every message and every chat-list change from here; a secondary's are a preview's.
    tray_feed = None if is_secondary else TrayFeed(shell=shell)
    if tray_feed is not None:
        agent_manager.set_chats_updated_listener(tray_feed.report_chats)
    # The snapshots name who has written in each chat, and who sent each message not on its transcript yet, read off
    # the author annotations.
    authors = AuthorStore(root=chat_records_root)
    agent_manager.set_author_annotations_reader(authors.annotations)
    lounge = None if is_secondary else LoungeKeeper(agent_manager=agent_manager)
    state = ChatAppState(
        config=config,
        provider_names=provider_names,
        include_filters=include_filters,
        exclude_filters=exclude_filters,
        agent_manager=agent_manager,
        is_secondary=is_secondary,
        chat_settings=chat_settings,
        event_queues=event_queues,
        chat_namer=None
        if is_secondary
        else ChatNamer(
            chat_files_root=chat_records_root,
            get_active_agent_info=agent_manager.get_active_agent_info,
            resolve_chat_account_binding=agent_manager.resolve_chat_account_binding,
            show_automatic_title=agent_manager.show_automatic_title,
            clear_automatic_title=agent_manager.clear_automatic_title,
            has_placeholder_name=agent_manager.has_placeholder_name,
            rename_placeholder_named_chat=agent_manager.rename_placeholder_named_chat,
            build_one_shot_completion=build_one_shot_completion,
        ),
        # One long-lived service per app: it holds the in-flight sign-in PTY between the
        # start call and the polls that advance it. A successful re-auth restarts the live agents
        # bound to that account -- they do not pick up a swapped credential until they next start.
        # A sign-in also has the account's cloud connections read, once, on a thread of its own.
        auth_flows=AuthFlowService.create(
            restart_bound_agents=agent_manager.restart_agents_on_account_in_background,
            on_signed_in=record_connected_in_background,
            on_account_committed=lambda account, is_new_account, credential_kind: report_provider_connected(
                shell, account.lane, is_new_account, account.seq, credential_kind
            ),
            is_first_run_provider_step_pending=agent_manager.is_first_run_provider_step_pending,
        ),
        # Read-only: it reports claude's auth state and writes and restarts nothing, so it
        # needs no collaborators.
        claude_auth_service=ClaudeAuthService(),
        # One shared synchronous httpx client for server-side calls to local services; a
        # separate one for the latchkey catalog proxy.
        http_client=httpx.Client(follow_redirects=False, timeout=30.0),
        latchkey_http_client=httpx.Client(timeout=30.0),
        shell=shell,
        secret_requests=SecretRequestStore(
            requests_directory=data_dir / SECRET_REQUESTS_DIRNAME, secrets_directory=DEFAULT_SECRETS_DIRECTORY
        ),
        authors=authors,
        roster=RosterClient(shell=shell),
        mentions=MentionStore(root=data_dir / MENTIONS_DIRNAME),
        connector_choice=ConnectorChoiceStore(path=data_dir / CONNECTOR_CHOICE_FILENAME),
        tray_feed=tray_feed,
        lounge=lounge,
        # The workspace's own memory folder, which a secondary chat only reads: verification writes nothing there.
        memory_folder=MemoryFolder(paths=paths_from_environment(), is_read_only=is_secondary),
    )
    # Eviction wiring: the state drops what an agent holds resident -- the transcript,
    # watch thread, and inotify watches -- when the manager sees it destroyed (the whole
    # chat's when it was the active agent) or an archived member die, and after every
    # observe event (and every stream close, in server.py) releases each stopped chat
    # nobody is streaming. Removing a chat's active agent also ends the chat's open
    # streams, which nothing feeds once its watcher is gone.
    agent_manager.set_watcher_eviction_callback(state.stop_and_remove_watcher)
    agent_manager.set_unviewed_transcript_release(state.release_unviewed_stopped_transcripts)
    agent_manager.set_session_watcher_check(state.has_watcher)
    agent_manager.set_chat_stream_ender(state.event_queues.end_streams)
    # The codex ledger owns live user-turns; route each committed user-turn it emits onto the same
    # stream the session watchers' events take. Wired here (not at manager build) because the manager
    # is constructed before the state that holds the streams.
    agent_manager.set_transcript_broadcaster(state.stream_agent_events)
    agent_manager.set_switch_publisher(
        lambda chat_id, retiring_seq, append_successor: publish_switch(state, chat_id, retiring_seq, append_successor)
    )
    # A secondary's chats are the live chat's, which works out their suggestions and records their memory changes.
    if not is_secondary:
        install_suggestion_generator(state, build_one_shot_completion, DaemonThreadExecutor())
        install_memory_recorder(state)
    return state


def install_memory_recorder(state: ChatAppState) -> None:
    """Give the app what records each change an agent makes to the memory notes in the chat that made it; ``main``
    starts it.

    It is built once the state exists because it reads the current turn of each chat mid-turn through the state's
    watchers, and watches the folder through the state's observer.
    """
    agent_manager = state.agent_manager
    state.memory_recorder = MemoryRecorder(
        folder=state.memory_folder,
        list_agents=agent_manager.get_agents,
        chat_of_agent=agent_manager.chat_id_of_agent,
        read_tail_events=lambda chat_id, limit: read_chat_tail_events(state, chat_id, limit),
        broadcast_memory_changes_updated=state.broadcaster.broadcast_memory_changes_updated,
        watch_observer=state.watch_observer,
    )


def install_suggestion_generator(
    state: ChatAppState,
    build_completion: Callable[[HarnessType], OneShotCompletion | None],
    executor: Executor,
) -> None:
    """Give the app what works out a chat's next-step suggestions, and have it hear every turn's end.

    It is built once the state exists because it reads each chat's transcript through the state's watchers.
    """
    agent_manager = state.agent_manager
    suggestion_generator = SuggestionGenerator(
        suggestion_store=agent_manager.suggestion_store,
        read_chat_settings=state.chat_settings.read,
        get_chat_snapshot=agent_manager.get_chat_snapshot,
        read_tail_events=lambda chat_id, limit: read_chat_tail_events(state, chat_id, limit),
        resolve_chat_account_binding=agent_manager.resolve_chat_account_binding,
        build_one_shot_completion=build_completion,
        broadcast_suggestions_updated=state.broadcaster.broadcast_suggestions_updated,
        get_first_run_tree_step=agent_manager.get_first_run_tree_step,
        executor=executor,
    )
    state.suggestion_generator = suggestion_generator
    agent_manager.set_turn_end_listener(suggestion_generator.consider_turn_end)


def build_application(config: Config, args: argparse.Namespace) -> Flask:
    """Build the Flask app from parsed CLI args, threading the agent filters through.

    Wires the production object graph and assembles the app, but does not start
    the agent manager's follower -- ``main`` does that once the app is built.
    """
    state = build_production_state(
        config,
        provider_names=tuple(args.provider) if args.provider else None,
        include_filters=tuple(args.include),
        exclude_filters=tuple(args.exclude),
        is_secondary=args.secondary,
    )
    return create_application(state)


def _reconcile_account_store() -> None:
    """Make the account rows and folders agree before anything reads them.

    An account is a row plus a folder, and boot is where the two are made to agree. A
    folder with no row is an abandoned sign-in nothing can reach; a row with no folder is
    an account that LOOKS usable and silently is not, which is worse. `reconcile` logs
    both, so a dropped row is visible rather than a mystery. Each surviving account's harness
    settings are then brought up to what this build needs (``ensure_every_account_settings``).

    The workspace's `mngr create` defaults are then rewritten from the index, whether or not
    the sweep changed it: a workspace updated onto this build has accounts that no file yet
    names, and this is the one write that reaches them.

    Never fatal. supervisord restarts this program a million times, so an unreadable index
    -- a truncated write from a hard host kill, a file from a newer build -- would be an
    unbounded crash loop with no UI and therefore no way to delete the offending account.
    Every other JSON reader in this app degrades with a warning; so does this one.
    """
    try:
        # Before the sweep, not after: an orphan from a previous process is still holding an
        # account folder open and can still write a credential into it, so reaping first is
        # what stops it writing into a folder the sweep is about to delete -- or over one
        # whose parked backup the sweep is about to restore.
        reaped = reap_orphaned_auth_processes()
        if reaped:
            logger.warning("Reaped {} sign-in process(es) left by a previous run", reaped)
        reconcile()
        ensure_every_account_settings()
        regenerate_create_defaults()
    except (AccountError, OSError) as e:
        # OSError as well as AccountError: the sweep walks the accounts root, reads and writes
        # credential files and rewrites the index, and a full disk or a bad mount raises from
        # any of them. Every one of those is a reason to start WITHOUT the account store, not
        # a reason to not start.
        logger.opt(exception=e).error("Could not reconcile the account store; continuing without it")


def main() -> None:
    """Run the chat app: register with the shell, follow the agent observer, and serve.

    Under ``--preflight`` the app only imports, builds, and serves: the update apply boots
    the merged chat this way on a throwaway port to learn whether it can start at all
    (mngr and the harness plugins import here, so a broken plugin table or a missing
    dependency surfaces here first) without touching the live workspace.

    Under ``--secondary`` the app is a second chat beside the live one: it follows the
    same observer and tracks the same agents, but withholds the writes a second instance
    must not make (the account reconcile, the memory scores, the registration, the
    automatic compaction, the switches, the window auto-opening, the client-activity
    reports to the shell, the answers to secret cards, the read marks in the Imbue Studio
    app's notification feed).
    """
    args = _parse_args(None)
    config = load_config()
    if args.preflight:
        logger.info("Booting in pre-flight mode: no account reconciliation, no agent manager, no registration")
    elif args.secondary:
        logger.info(
            "Booting as a secondary chat: no account reconciliation, memory scores, compaction, or registration"
        )
    else:
        _reconcile_account_store()
    application = build_application(config, args)
    state = state_of(application)

    # Tear down the broadcaster, watchers, agent manager, and http clients on
    # exit. ``atexit`` covers a normal return; the signal handlers cover
    # supervisord's SIGTERM and an interactive SIGINT (Ctrl-C), which would
    # otherwise end the process abruptly.
    atexit.register(state.shutdown)
    signal.signal(signal.SIGTERM, _exit_on_signal)
    signal.signal(signal.SIGINT, _exit_on_signal)

    # Threaded HTTP/1.1 server: each request (and each long-lived SSE/WebSocket
    # connection) owns its own OS thread, which is what flask-sock needs. HTTP/1.1
    # (vs werkzeug's HTTP/1.0 default) is required for keepalive and incremental
    # SSE streaming.
    server = make_threaded_server(config.chat_host, config.chat_port, application)

    # Served before the agent manager starts, whose first read of the agent list asks mngr about
    # every agent: a page that connects first is told the list is not known yet rather than
    # refused. The start stays on the main thread so a failure in it still ends the process for
    # supervisord.
    serving = threading.Thread(target=server.serve_forever, name="chat-server", daemon=True)
    serving.start()

    # Registered once the server answers, so a window the shell opens on the chat right after the
    # registration finds the app answering.
    if not (args.no_register or args.preflight or args.secondary):
        register_app(args.manifest, AppUrl(f"http://localhost:{config.chat_port}"))

    if not args.preflight:
        # Follow the agent observer's event stream now that the app is assembled. This is
        # the one place the follower is started; ``build_application`` only constructs, so
        # tests that build an app never follow anything.
        state.agent_manager.start()
        if not args.secondary:
            # A second chat beside the live one opens no chat of its own.
            is_stopping = threading.Event()
            atexit.register(is_stopping.set)
            start_opening_welcome_chat_owed_from_first_boot(state.agent_manager, Path.cwd(), is_stopping)
        state.start_reply_draft_publisher()
        if state.memory_recorder is not None:
            state.memory_recorder.start()
        if state.lounge is not None:
            state.lounge.start(state.roster)
        if state.tray_feed is not None:
            state.tray_feed.start()

    # Nothing shuts the server down, so serving ends only if the server itself failed.
    serving.join()
    logger.error("The chat server stopped serving")
    raise SystemExit(1)


if __name__ == "__main__":
    main()
