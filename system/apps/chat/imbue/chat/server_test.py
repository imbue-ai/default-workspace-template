"""Tests for the Flask server."""

import fcntl
import gc
import io
import json
import os
import threading
import time
import weakref
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from typing import Final
from typing import IO
from unittest.mock import patch
from urllib.parse import parse_qs
from urllib.parse import quote
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import pytest
from agent_memory.folder import MemoryFolder
from agent_memory.paths import paths_under_repo_root
from agent_memory.testing import note_draft
from app_manifest.manifest import load_manifest
from app_manifest.testing import assert_document_policy_admits_page
from chat_background_tasks.listing import chats_from_agents_payload
from disk_headroom.full import DISK_FULL_MESSAGE
from flask import Flask
from flask import Request
from flask import Response
from flask.testing import FlaskClient
from latchkey_access.gateway import GatewayAccess
from mngr_cli_contract.contract import assert_mngr_argv_valid
from onboarding_activity.markers import Marker
from onboarding_activity.markers import is_marked
from onboarding_activity.markers import mark
from oom_priority import bands
from pydantic import Field
from pydantic import SecretStr
from update_self_skill import update_agent_restarts
from update_self_skill import update_runtime
from update_self_skill.update_layout import APPS_REGISTRY_PATH
from watchdog.events import FileSystemEventHandler
from watchdog.observers.api import BaseObserver
from werkzeug.test import TestResponse
from workspace_bare_scripts import message_chat
from workspace_bare_scripts import room_agent
from workspace_layout.primitives import BubbleKind
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import ParticipantKind
from workspace_layout.roster import RosterDocument
from workspace_layout.shell_url import shell_base_url
from workspace_layout.testing import FakeShell
from workspace_layout.testing import roster_participant

from imbue.app_sdk.app_testing import assert_api_schema_describes_app
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.app_sdk.identity import parse_identity_header
from imbue.chat.accounts import INDEX_VERSION
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import delete_account
from imbue.chat.accounts import index_path
from imbue.chat.accounts import mint_account_dir
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import BACKGROUND_LIFECYCLE_STATE
from imbue.chat.activity_state import CompactionCause
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import COMPACT_UNAVAILABLE_SEND_FAILURE_KIND
from imbue.chat.agent_discovery import COMPACT_WHILE_BUSY_DETAIL
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.agent_discovery import agent_state_dir
from imbue.chat.agent_discovery import get_host_dir
from imbue.chat.agent_manager import AgentManager
from imbue.chat.agent_manager import FirstMessage
from imbue.chat.agent_manager import HandoffCapabilities
from imbue.chat.agent_manager import PENDING_COMPACTION_TIMEOUT_SECONDS
from imbue.chat.agent_manager import _build_chat_destroy_command
from imbue.chat.agent_manager import _build_chat_stop_command
from imbue.chat.attachments import get_uploads_directory
from imbue.chat.authors import AuthorStore
from imbue.chat.authors import author_prefix
from imbue.chat.authors import text_sha256
from imbue.chat.background_tasks import BackgroundTaskReader
from imbue.chat.build_app_request import BUILD_APP_REQUEST_BLOCK
from imbue.chat.build_app_request import BUILD_APP_REQUEST_TEXT
from imbue.chat.chat_fast_mode import ChatFastModeState
from imbue.chat.chat_naming import ChatNamer
from imbue.chat.chat_naming import chat_naming_prompt
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import FileChatRecordStore
from imbue.chat.chat_records import InMemoryChatRecordStore
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import SEED_FIRST_MESSAGE_FILENAME
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.chat_seed import mark_first_run_seed
from imbue.chat.chat_seed import seed_event_id
from imbue.chat.chat_settings import FastModeMode
from imbue.chat.chat_transcript import agent_switch_event_id
from imbue.chat.config import Config
from imbue.chat.errors import ChatAppError
from imbue.chat.event_queues import AgentEventQueues
from imbue.chat.first_run_tree import FirstRunTreeStep
from imbue.chat.first_run_tree import START_LEARN_LABEL
from imbue.chat.first_run_tree import START_SHOWCASE_LABEL
from imbue.chat.first_run_tree import write_first_run_tree
from imbue.chat.harnesses.claude.activity import CLAUDE_STARTUP_READY_MARKER
from imbue.chat.harnesses.claude.tap import ClaudeInterruptToComposer
from imbue.chat.harnesses.claude.tap import PERMISSIONS_WAITING_MARKER_FILENAME
from imbue.chat.harnesses.codex.ledger import CodexMessageLedger
from imbue.chat.harnesses.codex.ledger import ShoulderTapResult
from imbue.chat.harnesses.codex.live_connection import CodexConnectTimings
from imbue.chat.harnesses.codex.live_connection import CodexLiveConnection
from imbue.chat.harnesses.codex.model import codex_models_to_options
from imbue.chat.harnesses.codex.model import get_codex_model_options_path
from imbue.chat.harnesses.codex.model import read_codex_model_options
from imbue.chat.harnesses.codex.session import CodexHarnessSession
from imbue.chat.harnesses.codex.watcher import codex_sessions_dir
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.lanes import HARNESS_LABEL
from imbue.chat.harnesses.message_display import BACKGROUND_TASK_REPORT_TAG
from imbue.chat.harnesses.message_display import SEED_CONTEXT_TAG
from imbue.chat.harnesses.message_display import SecretResolutionVerdict
from imbue.chat.harnesses.message_display import format_secret_resolution_notice
from imbue.chat.harnesses.mock_one_shot_test import ScriptedOneShotCompletion
from imbue.chat.harnesses.mock_transcript_reader_test import ListTranscriptReader
from imbue.chat.harnesses.path_watch import SharedWatchObserver
from imbue.chat.harnesses.pi_coding.model import PiInterruptToComposer
from imbue.chat.harnesses.registry import build_interrupt_to_composer
from imbue.chat.harnesses.registry import build_shoulder_tap
from imbue.chat.harnesses.room.transcript import transcript_path
from imbue.chat.harnesses.session import FileHarnessSession
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps
from imbue.chat.main import install_suggestion_generator
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.message_stamps import MessageStampStore
from imbue.chat.mock_recurring_chats_store_test import WriteLimitedRecurringChatsStore
from imbue.chat.models import AgentFilesInterruptResponse
from imbue.chat.models import AgentFilesUpgrade
from imbue.chat.models import AgentStateItem
from imbue.chat.models import ChatPartlyDestroyedError
from imbue.chat.models import CreateChatRequest
from imbue.chat.models import CreatedChat
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import InterruptAgentRequest
from imbue.chat.models import ModelPick
from imbue.chat.models import NewRecurrenceRequest
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatPhase
from imbue.chat.models import SendMessageRequest
from imbue.chat.oom_prioritizer import ChatOomPrioritizer
from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceState
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import InMemoryRecurringChatsStore
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsStore
from imbue.chat.request_helpers import require_program_in_the_workspace
from imbue.chat.send_ledger import SendLedger
from imbue.chat.send_ledger import SendStillUnderWayError
from imbue.chat.server import COMPACT_WHILE_STOPPED_DETAIL
from imbue.chat.server import NAME_TAKEN_RENAME_REFUSAL_KIND
from imbue.chat.server import _DEFAULT_TAIL_COUNT
from imbue.chat.server import _agent_switch_options
from imbue.chat.server import _attributed_send
from imbue.chat.server import _bubble_new_chats_first_message
from imbue.chat.server import _open_chat_stream
from imbue.chat.server import _revive_and_retry_send
from imbue.chat.server import _room_first_message_hook
from imbue.chat.server import _send_room_mention
from imbue.chat.server import _stream_events
from imbue.chat.server import _stream_filtered_events
from imbue.chat.server import create_application
from imbue.chat.server import publish_switch
from imbue.chat.state import ChatAppState
from imbue.chat.state import state_of
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import Suggestion
from imbue.chat.suggestions import SuggestionSource
from imbue.chat.suggestions import write_chat_suggestions
from imbue.chat.testing import DiskFullStream
from imbue.chat.testing import EventsReader
from imbue.chat.testing import InlineExecutor
from imbue.chat.testing import ONE_PIXEL_PNG
from imbue.chat.testing import RecordingGateway
from imbue.chat.testing import RecordingMngrMessenger
from imbue.chat.testing import VanishedAgentMngrMessenger
from imbue.chat.testing import block_onboarding_markers
from imbue.chat.testing import build_temporary_secret_request_store
from imbue.chat.testing import build_test_state
from imbue.chat.testing import close_ws
from imbue.chat.testing import codex_image_generation_rollout_lines
from imbue.chat.testing import compact_summary_record
from imbue.chat.testing import drain_connecting_pushes
from imbue.chat.testing import drain_pushes
from imbue.chat.testing import is_chat_connecting
from imbue.chat.testing import make_agent_fixture
from imbue.chat.testing import make_chat_agent_entry
from imbue.chat.testing import make_chat_handoff_record
from imbue.chat.testing import make_chat_rebind_record
from imbue.chat.testing import make_generated_suggestions
from imbue.chat.testing import make_two_member_chat_record
from imbue.chat.testing import open_ws
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import seed_creating_chat
from imbue.chat.testing import seed_failed_chat
from imbue.chat.testing import serve_app
from imbue.chat.testing import turns_of_first_messages
from imbue.chat.testing import utc_iso_seconds_ago
from imbue.chat.testing import wait_until_true
from imbue.chat.testing import write_background_task_marker
from imbue.chat.testing import write_codex_rollout
from imbue.chat.testing import write_compacting_marker
from imbue.chat.testing import write_gated_mngr_binary
from imbue.chat.testing import write_plain_app_registry
from imbue.chat.testing import write_recording_mngr_binary
from imbue.chat.testing import write_scripted_mngr_binary
from imbue.chat.testing import write_workspace_with_a_user_built_app
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.chat.ws_broadcaster import provisional_chat_created_message
from imbue.concurrency_group.subprocess_utils import FinishedProcess
from imbue.concurrency_group.thread_utils import ObservableThread
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.mngr.api.find import AgentMatch
from imbue.mngr.errors import AgentIdNotFoundError
from imbue.mngr.errors import AgentStartError
from imbue.mngr.errors import MngrError
from imbue.mngr.primitives import AgentId
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_codex.app_server_client import CodexAppServerError
from imbue.mngr_codex.app_server_client import CodexModel

# Generous: the first receive can take several seconds on a loaded machine even
# though passing runs complete in well under a second -- the wait is pure
# scheduling delay, so a bigger cap costs nothing when healthy.
_WS_RECEIVE_TIMEOUT = 15.0


@pytest.fixture
def config() -> Config:
    return Config()


@pytest.fixture
def signed_in_account() -> str:
    """One provider account, because creating a chat requires one.

    There is no shared login to fall back to -- `resolve_binding` raises rather than binding an
    agent to nothing -- so a create with no account is refused with a 400. Tests about naming,
    conflicts and projects all create chats and none of them are about that.
    """
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    return account_id


@pytest.fixture
def messenger() -> RecordingMngrMessenger:
    """The messenger the shared app sends through: every send is recorded, none reaches mngr."""
    return RecordingMngrMessenger()


@pytest.fixture
def app(config: Config, signed_in_account: str, tmp_path: Path, messenger: RecordingMngrMessenger) -> Flask:
    # A create writes the chat's fast mode under this root; the default is this package's own data/.
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger, chat_files_root=tmp_path / "chats")
    state = build_test_state(config=config, agent_manager=manager)
    state.agent_manager.note_agent_list_known()
    return create_application(state)


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()


def test_the_chat_documents_are_served_under_the_document_policy(client: FlaskClient) -> None:
    """The chats document carries a policy a browser would run it under; the terminal frame and the markdown's
    images, video and audio from anywhere are admitted (the shared default admits images from the chat's own
    origin only; the sanitizer admits all three tags, see the frontend's markdown test), the composer's dictation
    may compile WebAssembly and download its speech model from Hugging Face and the CDN hosts it redirects to,
    scripts still come only from the chat's origin, and a non-page answer carries none."""
    page = client.get("/")

    assert page.status_code == 200
    assert_document_policy_admits_page(page)
    policy = page.headers["Content-Security-Policy"]
    assert "frame-src http: https:" in policy
    assert "img-src * data: blob:" in policy
    assert "media-src * data: blob:" in policy
    assert "script-src 'self' 'wasm-unsafe-eval'" in policy
    assert "connect-src 'self' https://huggingface.co https://*.hf.co" in policy
    assert "Content-Security-Policy" not in client.get("/api/health").headers


def test_list_agents_endpoint(client: FlaskClient) -> None:
    """The agents endpoint returns agent data."""
    with patch("imbue.chat.server.discover_agents") as mock_discover:
        mock_discover.return_value = [
            AgentInfo(
                id="agent-123",
                name="test-agent",
                state="RUNNING",
                agent_state_dir=Path("/tmp/test"),
                claude_config_dir=Path("/tmp/.claude"),
            )
        ]
        response = client.get("/api/agents")

    assert response.status_code == 200
    data = response.get_json()
    assert len(data["agents"]) == 1
    assert data["agents"][0]["name"] == "test-agent"
    assert data["agents"][0]["state"] == "RUNNING"


def _busy_fields_by_agent(payload: dict[str, Any]) -> dict[str, tuple[Any, ...]]:
    return {
        agent["id"]: (agent["chat_id"], agent["is_busy"], agent["background_tasks"]) for agent in payload["agents"]
    }


def test_the_agent_and_chat_listings_carry_each_chats_busy_verdict_and_pending_tasks(
    config: Config, tmp_path: Path
) -> None:
    """``/api/agents`` is what ``system/scripts/background_tasks.py`` asks first, so its answer is checked through the
    script's own parser; ``/api/chats`` carries the same facts on each snapshot."""
    reader = BackgroundTaskReader(root=tmp_path / "background_tasks")
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats", background_tasks=reader)
    state = build_test_state(config=config, agent_manager=manager)
    manager.note_agent_list_known()
    seed_agent_state(manager, "agent-waiting", name="Waiting", state="WAITING", activity_state=ActivityState.IDLE)
    seed_agent_state(manager, "agent-turn", name="Turn", activity_state=ActivityState.THINKING)
    seed_agent_state(manager, "agent-idle", name="Idle", state="WAITING", activity_state=ActivityState.IDLE)
    write_background_task_marker(reader, "agent-waiting", "task-1", os.getpid())
    manager._background_tasks_poller.poll_once()
    discovered = [
        AgentInfo(
            id=agent_id,
            name=agent_id,
            state="RUNNING",
            agent_state_dir=tmp_path / agent_id,
            claude_config_dir=tmp_path / ".claude",
        )
        for agent_id in ("agent-waiting", "agent-turn", "agent-idle")
    ]
    client = create_application(state).test_client()
    try:
        with patch("imbue.chat.server.discover_agents", return_value=discovered):
            agents_payload = client.get("/api/agents").get_json()
        # The tracked view answers from the app's own agent list, with no discovery.
        with patch("imbue.chat.server.discover_agents", side_effect=AssertionError("discovered")):
            tracked_payload = client.get("/api/agents?tracked=true").get_json()
        chats_payload = client.get("/api/chats").get_json()
    finally:
        state.shutdown()

    assert _busy_fields_by_agent(tracked_payload) == _busy_fields_by_agent(agents_payload)
    # The tracked view's states are the app's own, not discovery's.
    assert {agent["id"]: agent["state"] for agent in tracked_payload["agents"]}["agent-waiting"] == "WAITING"

    by_id = {agent["id"]: agent for agent in agents_payload["agents"]}
    assert {agent_id: (agent["chat_id"], agent["is_busy"]) for agent_id, agent in by_id.items()} == {
        "agent-waiting": ("agent-waiting", True),
        "agent-turn": ("agent-turn", True),
        "agent-idle": ("agent-idle", False),
    }
    (task,) = by_id["agent-waiting"]["background_tasks"]
    assert (task["source"], task["id"], task["pid"]) == ("run_in_background", "task-1", os.getpid())
    parsed = {chat.chat_id: chat for chat in chats_from_agents_payload(agents_payload)}
    assert [task.id for task in parsed["agent-waiting"].tasks] == ["task-1"]
    assert parsed["agent-turn"].is_busy and not parsed["agent-turn"].tasks

    chats = {chat["chat_id"]: chat for chat in chats_payload["chats"]}
    assert {chat_id: chat["status"] for chat_id, chat in chats.items()} == {
        "agent-waiting": "background",
        "agent-turn": "working",
        "agent-idle": "idle",
    }
    assert chats["agent-waiting"]["active_agent"]["is_busy"] is True
    assert chats["agent-waiting"]["active_agent"]["background_tasks"] == [
        {
            "id": "task-1",
            "source": "run_in_background",
            "harness": "",
            "kind": "",
            "description": "Rebuild the worker image",
            "started_at": "2026-10-08T12:00:00+00:00",
        }
    ]


def test_the_tracked_agent_listing_says_what_each_agent_is_and_when_its_chat_was_last_engaged_with(
    config: Config, tmp_path: Path
) -> None:
    """What the workspace memory command and the Caretaker read instead of running ``mngr list`` themselves: each
    agent's kind, its title, whether it was archived, whether it is the main chat's, and the engagement clock the
    chat's memory priority ages on."""
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
    state = build_test_state(config=config, agent_manager=manager)
    manager.note_agent_list_known()
    seed_agent_state(manager, "agent-main", name="main", state="WAITING", labels={"user_created": "true"})
    seed_agent_state(
        manager,
        "agent-trip",
        name="trip",
        state="WAITING",
        labels={"user_created": "true", "display_name": "Trip plan"},
    )
    seed_agent_state(manager, "agent-worker", name="fix-login", state="WAITING", labels={"agent_created": "true"})
    seed_agent_state(
        manager,
        "agent-stopped-worker",
        name="crystallize-news",
        state="STOPPED",
        labels={"agent_created": "true", "archived_at": "2026-12-10T03:00:00+00:00"},
    )
    # `launch-task` blanks the label when it revives a worker, which is not archived any more.
    seed_agent_state(
        manager,
        "agent-revived-worker",
        name="update-news",
        state="WAITING",
        labels={"agent_created": "true", "archived_at": ""},
    )
    seed_agent_state(manager, "agent-services", name="services", state="WAITING", labels={"is_primary": "true"})
    seed_agent_state(manager, "agent-room", name="lounge", state="WAITING", harness=HarnessType.ROOM)
    assert manager.make_main_chat(ChatId("agent-main"))
    before = time.time()
    manager.record_message_sent(ChatId("agent-trip"))
    client = create_application(state).test_client()
    try:
        payload = client.get("/api/agents?tracked=true").get_json()
    finally:
        state.shutdown()

    by_id = {agent["id"]: agent for agent in payload["agents"]}
    assert {
        agent_id: (agent["kind"], agent["title"], agent["is_main_chat"], agent["is_archived"])
        for agent_id, agent in by_id.items()
    } == {
        "agent-main": ("chat", "main", True, False),
        "agent-trip": ("chat", "Trip plan", False, False),
        "agent-worker": ("worker", "fix-login", False, False),
        "agent-stopped-worker": ("worker", "crystallize-news", False, True),
        "agent-revived-worker": ("worker", "update-news", False, False),
        "agent-services": ("primary", "services", False, False),
        "agent-room": ("room", "lounge", False, False),
    }
    # Only the messaged chat has an engagement stamp; none of them has a live process to floor the others.
    assert by_id["agent-trip"]["last_engaged_at"] >= before
    assert [agent_id for agent_id, agent in by_id.items() if agent["last_engaged_at"] is not None] == ["agent-trip"]


def test_the_tracked_agent_listing_waits_for_the_agent_list(config: Config) -> None:
    """Before the app has read its agent list, the tracked view has nothing true to say; the CLI reads the files."""
    client = create_application(build_test_state(config=config)).test_client()
    assert client.get("/api/agents?tracked=true").status_code == 503


def test_health_reports_whether_lifecycle_events_are_arriving(client: FlaskClient) -> None:
    """``/api/health`` stays ``ok`` for the pre-flight probe but says the stream is not feeding this instance."""
    response = client.get("/api/health")

    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "ok"
    assert data["agent_events"]["is_stream_healthy"] is False
    assert "not been started" in data["agent_events"]["detail"]


def test_http_errors_keep_their_status_codes(client: FlaskClient) -> None:
    """Routing-level HTTP errors pass through the unhandled-exception handler intact: a 405 stays a 405."""
    assert client.put("/api/chats/x/destroy").status_code == 405


def test_get_events_for_unknown_agent(client: FlaskClient) -> None:
    """Getting events for a nonexistent agent returns 404."""
    with patch("imbue.chat.server.discover_agents", return_value=[]):
        response = client.get("/api/chats/nonexistent/events")
    assert response.status_code == 404


def test_the_agent_keyed_aliases_are_gone(app: Flask) -> None:
    """Every per-chat route lives under ``/api/chats/`` alone; ``/api/agents`` is only the plain listing."""
    agent_keyed_rules = sorted(rule.rule for rule in app.url_map.iter_rules() if rule.rule.startswith("/api/agents"))
    assert agent_keyed_rules == ["/api/agents"]


def test_list_chats_answers_snapshots_once_the_agent_list_is_known(client: FlaskClient, app: Flask) -> None:
    """``GET /api/chats`` is 503 until the first agent list has been read, then lists every
    non-primary agent as a chat snapshot with its agent-level facts under ``active_agent``."""
    assert create_application(build_test_state()).test_client().get("/api/chats").status_code == 503

    agent_manager: AgentManager = state_of(app).agent_manager
    seed_agent_state(agent_manager, "agent-primary", name="system-services", labels={"is_primary": "true"})
    seed_agent_state(agent_manager, "agent-1", name="Chat-1", labels={"display_name": "Chat 1"})

    response = client.get("/api/chats")

    assert response.status_code == 200
    (chat,) = response.get_json()["chats"]
    assert chat["chat_id"] == "agent-1"
    assert chat["title"] == "Chat 1"
    assert chat["name"] == "Chat-1"
    assert chat["status"] == "idle"
    assert chat["agent_ids"] == ["agent-1"]
    assert chat["handoff"] is None
    assert chat["active_agent"]["agent_id"] == "agent-1"
    assert chat["active_agent"]["state"] == "RUNNING"


def test_subagent_route_refuses_an_agent_that_is_not_the_chats(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """The three-part subagent route names the chat's agent whose session the subagent ran
    under: an agent id that is not one of the chat's is 404, a member's reads."""
    _track_claude_agent(app, "agent-123", "test-agent", tmp_path / "claude_config")
    mismatched = client.get("/api/chats/agent-123/agents/agent-456/subagents/s1/events")
    matched = client.get("/api/chats/agent-123/agents/agent-123/subagents/s1/events")
    assert mismatched.status_code == 404
    assert mismatched.get_json()["detail"] == "Chat 'agent-123' has no agent 'agent-456'"
    assert mismatched.get_json()["kind"] == "side_conversation_gone"
    assert matched.status_code == 200
    assert matched.get_json() == {"events": [], "metadata": None}


def test_send_message_for_unknown_agent(client: FlaskClient) -> None:
    """Sending a message to a nonexistent agent returns 404."""
    with patch("imbue.chat.server.discover_agents", return_value=[]):
        response = client.post("/api/chats/nonexistent/message", json={"message": "hello"})
    assert response.status_code == 404


def test_a_send_to_a_chat_being_created_is_held_for_it() -> None:
    """A page that sends while its chat starts gets a 202 at once, and the chat app keeps the message until the agent
    lands, so a page closed meanwhile loses nothing."""
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    chat_id = ChatId(f"agent-{uuid4().hex}")
    with manager._lock:
        manager._provisional_chats[chat_id] = ProvisionalChat(
            chat_id=chat_id, name="Chat 1", account_id="acct-1", phase=ProvisionalChatPhase.CREATING
        )
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    response = client.post(f"/api/chats/{chat_id}/message", json={"message": "hello", "message_id": "m-1"})

    assert response.status_code == 202
    assert response.get_json() == {"status": "held", "phase": None}
    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None
    assert [(held.message_id, held.text) for held in proto.held_sends] == [("m-1", "hello")]


def _creating_chat_and_client(chat_id: ChatId) -> tuple[AgentManager, Any]:
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    with manager._lock:
        manager._provisional_chats[chat_id] = ProvisionalChat(
            chat_id=chat_id, name="Chat 1", account_id="acct-1", phase=ProvisionalChatPhase.CREATING
        )
    return manager, create_application(build_test_state(agent_manager=manager)).test_client()


def test_stop_on_a_chat_being_created_takes_back_its_held_sends() -> None:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)
    client.post(f"/api/chats/{chat_id}/message", json={"message": "first", "message_id": "m-1"})
    client.post(f"/api/chats/{chat_id}/message", json={"message": "second", "message_id": "m-2"})

    response = client.post(f"/api/chats/{chat_id}/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json() == {"block": "first\nsecond"}
    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None and proto.held_sends == ()


def test_a_chat_being_created_can_be_renamed_and_deleted_through_the_routes() -> None:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)

    renamed = client.post(f"/api/chats/{chat_id}/rename", json={"title": "Trip plans"})
    assert renamed.status_code == 200
    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None and proto.name == "Trip plans"

    deleted = client.post(f"/api/chats/{chat_id}/destroy", json={})
    assert deleted.status_code == 200
    assert manager.get_provisional_chat(chat_id) is None


def test_a_rename_to_another_chats_name_is_refused_with_the_name_taken_kind() -> None:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    other_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)
    with manager._lock:
        manager._provisional_chats[other_id] = ProvisionalChat(
            chat_id=other_id, name="Trip plans", account_id="acct-1", phase=ProvisionalChatPhase.CREATING
        )

    refused = client.post(f"/api/chats/{chat_id}/rename", json={"title": "trip-plans"})

    assert refused.status_code == 409
    assert refused.get_json() == {
        "detail": "A chat named 'trip-plans' already exists; pick another name",
        "kind": NAME_TAKEN_RENAME_REFUSAL_KIND,
    }
    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None and proto.name == "Chat 1"


def test_the_launch_choice_route_sets_the_account_and_model_of_a_chat_being_created(signed_in_account: str) -> None:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)

    chosen = client.post(
        f"/api/chats/{chat_id}/launch-choice",
        json={"account_id": signed_in_account, "model": {"model_id": "sonnet", "effort": None, "fast": False}},
    )
    refused = client.post(f"/api/chats/{chat_id}/launch-choice", json={"account_id": "no-such-account"})
    unknown = client.post(f"/api/chats/agent-{uuid4().hex}/launch-choice", json={"account_id": signed_in_account})

    assert chosen.status_code == 200
    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None and proto.account_id == signed_in_account
    assert proto.model_pick is not None and proto.model_pick.model_id == "sonnet"
    assert refused.status_code == 400
    assert unknown.status_code == 404


def test_stop_while_a_send_waits_for_a_starting_agent_takes_the_message_back_undelivered() -> None:
    """Claude is still starting (no ``session_started`` marker), so the send waits for it; Stop answers with
    the message at once, and the send then ends withdrawn, having handed mngr nothing."""
    agent_id = f"agent-{uuid4().hex}"
    state_dir = agent_state_dir(Path(os.environ["MNGR_HOST_DIR"]), agent_id)
    state_dir.mkdir(parents=True)
    agent_info = AgentInfo(
        id=agent_id,
        name="claude-agent",
        state="RUNNING",
        agent_state_dir=state_dir,
        claude_config_dir=state_dir / ".claude",
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    seed_agent_state(manager, agent_id, name="claude-agent", state="RUNNING")
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    send_responses: list[Any] = []
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        sender = threading.Thread(
            target=lambda: send_responses.append(
                client.post(f"/api/chats/{agent_id}/message", json={"message": "hello", "message_id": "m-1"})
            )
        )
        sender.start()
        wait_until_true(lambda: is_chat_connecting(manager, agent_id), 5, "the send to wait for the agent")

        stopped = client.post(f"/api/chats/{agent_id}/drain-to-composer")
        sender.join(timeout=5)

    assert stopped.get_json() == {"block": "hello"}
    assert not is_chat_connecting(manager, agent_id)
    [sent] = send_responses
    assert sent.status_code == 200
    assert sent.get_json() == {"status": "withdrawn"}
    assert messenger.sent == []


def test_send_message_is_not_ready_until_the_agent_list_is_known() -> None:
    """Before the first agent list has been read, a send answers 503, never 404: a 404 is what
    makes an in-workspace sender deliver around the chat app, and an id that is merely not
    loaded yet is not unknown."""
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    response = client.post("/api/chats/agent-00000000000000000000000000000009/message", json={"message": "hello"})

    assert response.status_code == 503
    assert "agent list" in response.get_json()["detail"]


def _upload_relative_path(stored_path: str) -> str:
    """Extract the ``<subdir>/<name>`` part of an absolute upload path."""
    return stored_path.split("/uploads/", 1)[1]


def test_upload_attachment_stores_file_and_returns_path(client: FlaskClient) -> None:
    """Uploading a file stores it under data/uploads/ and returns its path and size."""
    response = client.post(
        "/api/uploads",
        data={"file": (io.BytesIO(b"image-bytes"), "diagram.png")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 201
    data = response.get_json()
    assert "/uploads/" in data["path"]
    assert data["path"].endswith("/diagram.png")
    assert data["size"] == len(b"image-bytes")
    assert Path(data["path"]).read_bytes() == b"image-bytes"


def test_upload_attachment_without_file_returns_400(client: FlaskClient) -> None:
    """Posting with no file part is a 400."""
    response = client.post("/api/uploads", data={}, content_type="multipart/form-data")

    assert response.status_code == 400


def test_serve_attachment_returns_stored_bytes(client: FlaskClient) -> None:
    """A stored attachment can be fetched back for preview."""
    upload = client.post(
        "/api/uploads",
        data={"file": (io.BytesIO(b"hello-bytes"), "note.txt")},
        content_type="multipart/form-data",
    )
    relative_path = _upload_relative_path(upload.get_json()["path"])

    response = client.get(f"/api/uploads/{relative_path}")

    assert response.status_code == 200
    assert response.data == b"hello-bytes"


def test_serve_attachment_missing_returns_404(client: FlaskClient) -> None:
    """Fetching an unknown attachment is a 404."""
    response = client.get("/api/uploads/deadbeef/missing.png")

    assert response.status_code == 404


def test_delete_attachment_removes_stored_file(client: FlaskClient) -> None:
    """Deleting an attachment removes it from disk and from later fetches."""
    upload = client.post(
        "/api/uploads",
        data={"file": (io.BytesIO(b"bye-bytes"), "remove-me.txt")},
        content_type="multipart/form-data",
    )
    stored_path = upload.get_json()["path"]
    relative_path = _upload_relative_path(stored_path)

    delete_response = client.delete(f"/api/uploads/{relative_path}")

    assert delete_response.status_code == 200
    assert not Path(stored_path).exists()
    assert client.get(f"/api/uploads/{relative_path}").status_code == 404


def test_delete_attachment_missing_is_ok(client: FlaskClient) -> None:
    """Deleting an unknown attachment still reports success (idempotent)."""
    response = client.delete("/api/uploads/deadbeef/missing.png")

    assert response.status_code == 200


_UPLOAD_CHAT_ID = "agent-0000000000000000000000000000c4a7"


def test_a_chat_upload_is_stored_in_the_chats_folder_served_and_deleted(client: FlaskClient, app: Flask) -> None:
    """A chat's own upload lands under its folder in the chat files root, is served and deleted through the chat's
    route, and is not reachable through the workspace uploads route."""
    upload = client.post(
        f"/api/chats/{_UPLOAD_CHAT_ID}/uploads",
        data={"file": (io.BytesIO(b"pasted words"), "pasted-text-1.txt")},
        content_type="multipart/form-data",
    )

    assert upload.status_code == 201
    stored = Path(upload.get_json()["path"])
    chats_root = state_of(app).agent_manager.chat_files_root.absolute()
    assert stored.is_absolute()
    assert stored.parent.parent == chats_root / _UPLOAD_CHAT_ID / "uploads"
    assert stored.read_bytes() == b"pasted words"
    relative_path = _upload_relative_path(str(stored))
    assert client.get(f"/api/chats/{_UPLOAD_CHAT_ID}/uploads/{relative_path}").data == b"pasted words"
    assert client.get(f"/api/uploads/{relative_path}").status_code == 404

    assert client.delete(f"/api/chats/{_UPLOAD_CHAT_ID}/uploads/{relative_path}").status_code == 200
    assert not stored.exists()


def test_a_chat_upload_refuses_an_id_that_is_not_a_chats(client: FlaskClient) -> None:
    """The chat id names a folder, so one not shaped like a chat's is refused before anything is written."""
    response = client.post(
        "/api/chats/not-a-chat/uploads",
        data={"file": (io.BytesIO(b"x"), "pasted-text-1.txt")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 404
    assert client.get("/api/chats/not-a-chat/uploads/abc/pasted-text-1.txt").status_code == 404
    assert client.delete("/api/chats/not-a-chat/uploads/abc/pasted-text-1.txt").status_code == 404


class _DiskFullUploadRequest(Request):
    def _get_file_stream(
        self,
        total_content_length: int | None,
        content_type: str | None,
        filename: str | None = None,
        content_length: int | None = None,
    ) -> IO[bytes]:
        return DiskFullStream()


@pytest.mark.parametrize("is_chat_scoped", [False, True], ids=["workspace", "chat"])
def test_an_upload_the_full_disk_refuses_answers_the_disk_full_line(app: Flask, is_chat_scoped: bool) -> None:
    """Both upload routes answer 507 with the one line the composer shows, and leave no partial copy behind."""
    app.request_class = _DiskFullUploadRequest
    if is_chat_scoped:
        route = f"/api/chats/{_UPLOAD_CHAT_ID}/uploads"
        uploads_directory = state_of(app).agent_manager.chat_files_root / _UPLOAD_CHAT_ID / "uploads"
    else:
        route = "/api/uploads"
        uploads_directory = get_uploads_directory()

    response = app.test_client().post(
        route,
        data={"file": (io.BytesIO(b"too big"), "big.bin")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 507
    assert response.get_json()["detail"] == DISK_FULL_MESSAGE
    assert list(uploads_directory.iterdir()) == []


def test_a_chats_uploads_go_with_the_chat_when_it_is_destroyed(tmp_path: Path) -> None:
    """A pasted text lives in the chat's folder, so the chat's destroy removes it with the rest of the chat."""
    mngr_binary, _log_path = write_recording_mngr_binary(tmp_path)
    chats_root = tmp_path / "chats"
    manager = AgentManager.build(
        WebSocketBroadcaster(),
        messenger=RecordingMngrMessenger(),
        mngr_binary=mngr_binary,
        chat_record_store=FileChatRecordStore(root=chats_root),
        chat_files_root=chats_root,
    )
    manager.note_agent_list_known()
    seed_agent_state(manager, _UPLOAD_CHAT_ID, name="Chat-1")
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    upload = client.post(
        f"/api/chats/{_UPLOAD_CHAT_ID}/uploads",
        data={"file": (io.BytesIO(b"pasted words"), "pasted-text-1.txt")},
        content_type="multipart/form-data",
    )
    stored = Path(upload.get_json()["path"])
    assert stored.exists()

    assert client.post(f"/api/chats/{_UPLOAD_CHAT_ID}/destroy").status_code == 200

    assert not stored.exists()
    assert not (chats_root / _UPLOAD_CHAT_ID).exists()


def test_get_events_with_session_files(client: FlaskClient, app: Flask, tmp_path: Path) -> None:
    """Getting events for an agent with session files returns parsed events, each naming its agent."""
    claude_config_dir = tmp_path / "claude_config"
    agent_state_dir = _track_claude_agent(app, "agent-123", "test-agent", claude_config_dir)

    projects_dir = claude_config_dir / "projects" / "hash123"
    projects_dir.mkdir(parents=True)

    session_id = "test-session-id"
    session_file = projects_dir / f"{session_id}.jsonl"
    session_file.write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "uuid-1",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {"role": "user", "content": "Hello"},
            }
        )
        + "\n"
        + json.dumps(
            {
                "type": "assistant",
                "uuid": "uuid-2",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {
                    "role": "assistant",
                    "model": "claude-opus-4-6",
                    "content": [{"type": "text", "text": "Hi!"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            }
        )
        + "\n"
    )

    (agent_state_dir / "claude_session_id_history").write_text(f"{session_id}\n")

    response = client.get("/api/chats/agent-123/events")

    assert response.status_code == 200
    data = response.get_json()
    assert len(data["events"]) == 2
    assert data["events"][0]["type"] == "user_message"
    assert data["events"][0]["content"] == "Hello"
    assert data["events"][1]["type"] == "assistant_message"
    assert data["events"][1]["text"] == "Hi!"
    assert [event["agent_id"] for event in data["events"]] == ["agent-123", "agent-123"]


def test_get_event_detail_serves_and_404s(client: FlaskClient, app: Flask, tmp_path: Path) -> None:
    """The detail endpoint reconstructs one event's full payloads from disk, and answers a
    clean 404 (the frontend's quiet placeholder) for an unknown event."""
    claude_config_dir = tmp_path / "claude_config"
    agent_state_dir = _track_claude_agent(app, "agent-123", "test-agent", claude_config_dir)
    projects_dir = claude_config_dir / "projects" / "hash123"
    projects_dir.mkdir(parents=True)
    session_id = "detail-session"
    session_file = projects_dir / f"{session_id}.jsonl"
    session_file.write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "uuid-r",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "z" * 9000}],
                },
            }
        )
        + "\n"
    )
    (agent_state_dir / "claude_session_id_history").write_text(f"{session_id}\n")

    events = client.get("/api/chats/agent-123/events").get_json()["events"]
    result_event = next(e for e in events if e["type"] == "tool_result")
    # Payload-free wire: the output is not on the event.
    assert "output" not in result_event
    assert result_event["output_chars"] == 9000

    detail = client.get(f"/api/chats/agent-123/events/{result_event['event_id']}/detail")
    assert detail.status_code == 200
    assert detail.get_json()["output"] == "z" * 9000

    missing = client.get("/api/chats/agent-123/events/not-a-real-event/detail")
    assert missing.status_code == 404


def test_event_image_route_serves_a_codex_generated_image_and_404s(client: FlaskClient, app: Flask) -> None:
    """The bytes behind a tool result's ``image_count``: inline, as a download, and 404 past the end."""
    write_codex_rollout(
        Path(os.environ["MNGR_HOST_DIR"]) / "agents" / "agent-456", codex_image_generation_rollout_lines()
    )
    seed_agent_state(state_of(app).agent_manager, "agent-456", name="codex-agent", harness=HarnessType.CODEX)

    events = client.get("/api/chats/agent-456/events").get_json()["events"]
    result_event = next(e for e in events if e["type"] == "tool_result")
    assert result_event["image_count"] == 1
    assert result_event["is_generated_image"] is True

    image_url = f"/api/chats/agent-456/events/{result_event['event_id']}/images/0"
    inline = client.get(image_url)
    assert inline.status_code == 200
    assert inline.mimetype == "image/png"
    assert inline.data == ONE_PIXEL_PNG
    assert "attachment" not in inline.headers.get("Content-Disposition", "")

    download = client.get(f"{image_url}?download")
    assert download.data == ONE_PIXEL_PNG
    assert download.headers["Content-Disposition"].startswith("attachment")

    assert client.get(f"/api/chats/agent-456/events/{result_event['event_id']}/images/1").status_code == 404
    assert client.get("/api/chats/agent-456/events/codex-result-unknown/images/0").status_code == 404


def _claude_agent_info_with_one_message(tmp_path: Path, agent_id: str, state: str) -> AgentInfo:
    """A claude agent whose transcript on disk holds one user message, "hello"."""
    agent_state_dir = tmp_path / agent_id / "agent_state"
    agent_state_dir.mkdir(parents=True)
    claude_config_dir = tmp_path / agent_id / "claude_config"
    (claude_config_dir / "projects" / "hash123").mkdir(parents=True)
    (claude_config_dir / "projects" / "hash123" / "s1.jsonl").write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "u1",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {"role": "user", "content": "hello"},
            }
        )
        + "\n"
    )
    (agent_state_dir / "claude_session_id_history").write_text("s1\n")
    return AgentInfo(
        id=agent_id,
        name=agent_id,
        state=state,
        agent_state_dir=agent_state_dir,
        claude_config_dir=claude_config_dir,
    )


def test_every_chat_on_one_account_watches_through_one_observer_holding_one_watch_of_its_projects_tree(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The chats of one account all watch that account's projects tree; the app watches it once, through one
    observer, however many of them are open."""
    state = build_test_state()
    account_dir = tmp_path / "account"
    (account_dir / "projects" / "hash123").mkdir(parents=True)
    # Another app's observer starting meanwhile: the suite runs in one process, where an earlier test's watcher can
    # still be subscribing.
    other_apps_observer = SharedWatchObserver.build()
    other_apps_observer.subscribe(tmp_path_factory.mktemp("another-app"), False, FileSystemEventHandler())
    try:
        for index in range(4):
            agent_id = f"account-chat-{index}"
            agent_state_dir = tmp_path / agent_id
            agent_state_dir.mkdir()
            (agent_state_dir / "claude_session_id_history").write_text(f"s{index}\n")
            info = AgentInfo(
                id=agent_id,
                name=agent_id,
                state="RUNNING",
                agent_state_dir=agent_state_dir,
                claude_config_dir=account_dir,
            )
            state.get_or_create_watcher(info)

        def app_watches() -> list[tuple[BaseObserver, str]]:
            # Each watch of this test's tree, with the observer holding it: that tree is what tells this app's
            # observers from every other one in the process. An observer's emitters are copied in one step, since the
            # chats' watcher threads add to them as this reads.
            return [
                (thread, emitter.watch.path)
                for thread in threading.enumerate()
                if isinstance(thread, BaseObserver)
                for emitter in tuple(thread.emitters)
                if Path(emitter.watch.path).is_relative_to(tmp_path)
            ]

        def watch_count(path: Path) -> int:
            return sum(1 for _, watched in app_watches() if watched == str(path))

        # Each chat's own state dir is watched once its watcher has subscribed to everything.
        wait_until_true(
            lambda: all(watch_count(tmp_path / f"account-chat-{index}") == 1 for index in range(4)),
            5.0,
            "every chat's watches in place",
        )
        assert watch_count(account_dir / "projects") == 1
        assert len({observer for observer, _ in app_watches()}) == 1
    finally:
        other_apps_observer.close()
        state.shutdown()


def test_stop_and_remove_watcher_evicts_and_rebuilds_on_demand(tmp_path: Path) -> None:
    """Eviction releases the watcher (resident transcript, watch thread); a later read
    rebuilds it from disk transparently -- the chat-memory lifecycle's two halves."""
    state = build_test_state()
    agent_info = _claude_agent_info_with_one_message(tmp_path, "evictable-agent", "RUNNING")

    first = state.get_or_create_watcher(agent_info)
    assert state.watchers == {"evictable-agent": first}
    assert len(first.get_all_events()) == 1

    state.stop_and_remove_watcher("evictable-agent")
    assert state.watchers == {}
    # Idempotent for an unknown/already-evicted agent.
    state.stop_and_remove_watcher("evictable-agent")

    rebuilt = state.get_or_create_watcher(agent_info)
    assert rebuilt is not first
    assert [e["content"] for e in rebuilt.get_all_events()] == ["hello"]
    state.shutdown()


def test_a_watcher_whose_build_raises_is_not_kept_and_the_next_read_builds_it_again(tmp_path: Path) -> None:
    """Here the build fails on a rollout that vanishes as it is listed, stood in for by a dangling symlink."""
    state = build_test_state()
    agent_state_dir = tmp_path / "agent_state"
    vanished_rollout = (
        codex_sessions_dir(agent_state_dir) / "2026" / "08" / "02" / "rollout-2026-08-02T00-00-00-gone.jsonl"
    )
    vanished_rollout.parent.mkdir(parents=True)
    vanished_rollout.symlink_to(tmp_path / "archived-rollout.jsonl")
    agent_info = AgentInfo(
        id="codex-agent",
        name="codex-agent",
        state="RUNNING",
        agent_state_dir=agent_state_dir,
        claude_config_dir=tmp_path / "unused",
        harness=HarnessType.CODEX,
    )
    try:
        with pytest.raises(OSError):
            state.get_or_create_watcher(agent_info)
        assert state.watchers == {}
        assert "codex-agent" not in state.agent_manager._main_session_filter_by_agent
        assert "codex-agent" not in state.agent_manager._queue_idle_handler_by_agent
        assert "codex-agent" not in state.agent_manager._queue_busy_handler_by_agent

        vanished_rollout.unlink()
        write_codex_rollout(
            agent_state_dir,
            [
                {
                    "timestamp": "2026-08-03T00:00:01Z",
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": "hello"},
                }
            ],
        )
        rebuilt = state.get_or_create_watcher(agent_info)
        assert state.watchers == {"codex-agent": rebuilt}
        assert [event["content"] for event in rebuilt.get_all_events()] == ["hello"]
    finally:
        state.shutdown()


def test_an_evicted_watcher_of_an_agent_still_tracked_is_released(tmp_path: Path) -> None:
    state = build_test_state()
    agent_info = _claude_agent_info_with_one_message(tmp_path, "stopped-agent", "RUNNING")
    try:
        evicted = weakref.ref(state.get_or_create_watcher(agent_info))
        state.stop_and_remove_watcher("stopped-agent")
        gc.collect()
        assert evicted() is None
    finally:
        state.shutdown()


def test_an_evicted_watcher_of_a_removed_agent_is_released(tmp_path: Path) -> None:
    """Once a removed agent's watcher is evicted and its tracking stopped, nothing the manager registered for it keeps
    the watcher, and the transcript it holds, in memory."""
    state = build_test_state()
    agent_info = _claude_agent_info_with_one_message(tmp_path, "removed-agent", "RUNNING")
    try:
        evicted = weakref.ref(state.get_or_create_watcher(agent_info))
        state.stop_and_remove_watcher("removed-agent")
        state.agent_manager._stop_activity_tracking("removed-agent")
        gc.collect()
        assert evicted() is None
    finally:
        state.shutdown()


def _presence(sequence: int, state: PresenceState, is_focused: bool) -> PresenceReport:
    return PresenceReport(
        instance_id="page-4417", client_id="client-4417", state=state, is_focused=is_focused, sequence=sequence
    )


def test_reply_drafts_read_only_a_chat_a_page_streams_and_shows_focused(tmp_path: Path) -> None:
    """The pane polling behind reply drafts runs for the chat the user is looking at, never for a
    chat in the background: streamed but hidden, streamed but unfocused, or shown but not streamed."""
    state = build_test_state()
    seed_agent_state(state.agent_manager, "looked-at-agent", name="looked-at-agent", state="RUNNING")
    agent_info = _claude_agent_info_with_one_message(tmp_path, "looked-at-agent", "RUNNING")
    chat_id = ChatId("looked-at-agent")
    try:
        state.get_or_create_watcher(agent_info)
        state.agent_manager.record_presence(chat_id, _presence(1, PresenceState.VISIBLE, is_focused=True))
        # Shown and focused, but no page streams it.
        assert state.list_watched_agents() == []

        stream = state.event_queues.register(str(chat_id))
        assert [agent_id for _, agent_id, _ in state.list_watched_agents()] == ["looked-at-agent"]

        state.agent_manager.record_presence(chat_id, _presence(2, PresenceState.VISIBLE, is_focused=False))
        assert state.list_watched_agents() == []

        state.agent_manager.record_presence(chat_id, _presence(3, PresenceState.HIDDEN, is_focused=True))
        assert state.list_watched_agents() == []

        state.agent_manager.record_presence(chat_id, _presence(4, PresenceState.VISIBLE, is_focused=True))
        state.event_queues.unregister(str(chat_id), stream)
        assert state.list_watched_agents() == []
    finally:
        state.shutdown()


def test_a_stopped_chat_read_after_its_stop_is_released_once_nobody_streams_it(tmp_path: Path) -> None:
    """Reading a stopped chat rebuilds its transcript; the release drops that rebuild, but not
    while a stream of the chat is open or a send is reviving it, and never a running chat's."""
    state = build_test_state()
    seed_agent_state(state.agent_manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    seed_agent_state(state.agent_manager, "running-agent", name="running-agent", state="RUNNING")
    stopped_info = _claude_agent_info_with_one_message(tmp_path, "stopped-agent", "STOPPED")
    running_info = _claude_agent_info_with_one_message(tmp_path, "running-agent", "RUNNING")
    try:
        state.get_or_create_watcher(stopped_info)
        running_watcher = state.get_or_create_watcher(running_info)

        # A viewer's stream holds the stopped chat's transcript.
        stream = state.event_queues.register("stopped-agent")
        state.release_unviewed_stopped_transcripts()
        assert set(state.watchers) == {"stopped-agent", "running-agent"}
        state.event_queues.unregister("stopped-agent", stream)

        # So does a send reviving it, which built the watcher before starting the agent.
        with state.agent_manager.track_connecting_send("stopped-agent", "reviving-send", "hello") as mark_connecting:
            mark_connecting(True)
            state.release_unviewed_stopped_transcripts()
            assert set(state.watchers) == {"stopped-agent", "running-agent"}

        # With neither, the next release drops it; the running chat keeps its own.
        state.release_unviewed_stopped_transcripts()
        assert state.watchers == {"running-agent": running_watcher}
    finally:
        state.shutdown()


class _ReleasingWhileSeedingAgentManager(AgentManager):
    """Runs the chat app's release once, while a watcher is seeded and before it starts."""

    release: Callable[[], None] | None = None

    def update_session_events(self, agent_id: str, events: list[dict[str, Any]]) -> None:
        release, self.release = self.release, None
        if release is not None:
            release()
        super().update_session_events(agent_id, events)


@pytest.mark.flaky
def test_a_watcher_released_before_it_starts_leaves_no_watch_thread_running(tmp_path: Path) -> None:
    manager = _ReleasingWhileSeedingAgentManager.build(WebSocketBroadcaster())
    state = build_test_state(agent_manager=manager)
    seed_agent_state(manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    stopped_info = _claude_agent_info_with_one_message(tmp_path, "stopped-agent", "STOPPED")
    manager.release = state.release_unviewed_stopped_transcripts
    threads_before = set(threading.enumerate())
    try:
        watcher = state.get_or_create_watcher(stopped_info)

        assert state.watchers == {}
        assert len(watcher.get_all_events()) == 1
        assert set(threading.enumerate()) - threads_before == set()
    finally:
        state.shutdown()


def test_opening_a_stopped_chats_stream_keeps_the_watcher_through_a_release_while_it_is_built() -> None:
    """The release spares only a chat with an open stream, so a release landing while the stream's watcher
    is built must already count the stream, or the stream opens with nothing feeding it."""
    manager = _ReleasingWhileSeedingAgentManager.build(WebSocketBroadcaster())
    state = build_test_state(agent_manager=manager)
    manager.note_agent_list_known()
    seed_agent_state(manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    manager.release = state.release_unviewed_stopped_transcripts
    try:
        # Called in an app context rather than through the test client, which reads the first frame (the
        # first keepalive, seconds away) before it returns.
        with create_application(state).app_context():
            response = _stream_events("stopped-agent")

        assert response.status_code == 200
        assert manager.release is None
        assert set(state.watchers) == {"stopped-agent"}
        response.close()
    finally:
        state.shutdown()


def test_a_stopped_chat_is_released_as_soon_as_its_last_stream_closes() -> None:
    """Waiting for the next observe event would keep a stopped chat nobody is viewing resident for minutes.

    The release waits for the response's close: closing the generator alone is what a GC sweep does to an
    abandoned one, on whatever thread it lands, so it unregisters the stream but releases nothing."""
    state = build_test_state()
    state.agent_manager.note_agent_list_known()
    seed_agent_state(state.agent_manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    try:
        with create_application(state).app_context():
            response = _stream_events("stopped-agent")
        frames = response.response
        assert isinstance(frames, Generator)
        state.event_queues.broadcast("stopped-agent", {"type": "probe"})
        next(frames)
        assert set(state.watchers) == {"stopped-agent"}

        frames.close()
        assert not state.event_queues.has_consumers("stopped-agent")
        assert set(state.watchers) == {"stopped-agent"}

        response.close()

        assert state.watchers == {}
    finally:
        state.shutdown()


def test_a_stream_response_closed_before_its_first_frame_releases_its_stopped_chat() -> None:
    """A HEAD request runs the stream's view, which registers the stream, but sends no body, so the frame
    generator is closed before it ever starts and its own cleanup never runs."""
    state = build_test_state()
    state.agent_manager.note_agent_list_known()
    seed_agent_state(state.agent_manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    try:
        # Buffered, so the client closes the body once it is read, as the server does after sending it.
        response = create_application(state).test_client().head("/api/chats/stopped-agent/stream", buffered=True)

        assert response.status_code == 200
        assert not state.event_queues.has_consumers("stopped-agent")
        assert state.watchers == {}
    finally:
        state.shutdown()


def test_a_stream_whose_feed_fails_to_build_no_longer_counts_as_open() -> None:
    """The release spares a chat with an open stream, so a stream left registered after its feed failed to
    build would keep the chat's transcripts resident for good."""
    state = build_test_state()

    def failing_build() -> None:
        raise ChatAppError("the transcript could not be read")

    try:
        with pytest.raises(ChatAppError):
            _open_chat_stream(state, "stopped-agent", failing_build)
        assert not state.event_queues.has_consumers("stopped-agent")

        _open_chat_stream(state, "stopped-agent", lambda: None)
        assert state.event_queues.has_consumers("stopped-agent")
    finally:
        state.shutdown()


class _OpeningAStreamDuringTheCheckEventQueues(AgentEventQueues):
    """On the first consumer check, opens a stream of the chat (register, then build its watcher) on another
    thread, and lets it run before the check answers."""

    def __init__(self, open_stream: Callable[[], None]) -> None:
        super().__init__()
        self._open_stream = open_stream
        self.opener: threading.Thread | None = None

    def has_consumers(self, chat_id: str) -> bool:
        has_consumers = super().has_consumers(chat_id)
        if self.opener is None:
            self.opener = threading.Thread(target=self._open_stream)
            self.opener.start()
            # An unblocked opener finishes well within this; one waiting on the release's lock does not.
            self.opener.join(timeout=0.5)
        return has_consumers


def test_a_stream_opening_while_the_release_checks_for_one_keeps_a_watcher(tmp_path: Path) -> None:
    """The release's check for an open stream and its eviction have to be one step against the stream's
    watcher build, or a stream opening in between takes the watcher the release then stops."""
    state = build_test_state()
    seed_agent_state(state.agent_manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    stopped_info = _claude_agent_info_with_one_message(tmp_path, "stopped-agent", "STOPPED")
    state.get_or_create_watcher(stopped_info)

    def open_stream() -> None:
        state.event_queues.register("stopped-agent")
        state.get_or_create_watcher(stopped_info)

    event_queues = _OpeningAStreamDuringTheCheckEventQueues(open_stream)
    state.event_queues = event_queues
    try:
        state.release_unviewed_stopped_transcripts()
        assert event_queues.opener is not None
        event_queues.opener.join(timeout=10)

        assert event_queues.has_consumers("stopped-agent")
        assert set(state.watchers) == {"stopped-agent"}
    finally:
        state.shutdown()


def _fake_watcher(
    get_all_events: Callable[[], list[dict[str, Any]]],
    start: Callable[[], None],
    stop: Callable[[], None] = lambda: None,
) -> SimpleNamespace:
    """A stand-in for ``build_watcher``'s result: no-op queue hooks around the given seed, start, and stop."""
    return SimpleNamespace(
        set_queue_snapshot_callback=lambda _callback: None,
        set_finished_tasks_callback=lambda _callback: None,
        notify_idle=lambda: [],
        notify_busy=lambda: None,
        set_flush_hooks=lambda _send, _is_alive, _note_resent: None,
        set_watch_observer=lambda _watch_observer: None,
        is_main_session_event=lambda _event: True,
        get_all_events=get_all_events,
        start=start,
        stop=stop,
    )


class _ResendChoiceRecordingMngrMessenger(RecordingMngrMessenger):
    """A recording messenger that also records whether each send may be sent again when unconfirmed."""

    resend_choices: list[bool] = []

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        self.resend_choices.append(is_resent_when_unsure)
        return super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)


def _client_over(messenger: RecordingMngrMessenger) -> tuple[AgentManager, FlaskClient]:
    """A chat app whose agent list is known and whose sends go to ``messenger``, with a client for its routes."""
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    return manager, create_application(build_test_state(agent_manager=manager)).test_client()


def test_the_antigravity_flush_leaves_an_unconfirmed_block_to_its_own_next_pass() -> None:
    """The flush retries a block it did not see land only while no turn is open, so mngr's send is not repeated."""
    messenger = _ResendChoiceRecordingMngrMessenger()
    state = build_test_state(agent_manager=AgentManager.build(WebSocketBroadcaster(), messenger=messenger))
    flush_sends: list[Callable[[str], bool]] = []
    fake_watcher = _fake_watcher(lambda: [], lambda: None)
    fake_watcher.set_flush_hooks = lambda send, _is_alive, _note_resent: flush_sends.append(send)
    try:
        with patch("imbue.chat.state.build_watcher", return_value=fake_watcher):
            state.get_or_create_watcher(_agent_info(harness=HarnessType.ANTIGRAVITY))
        (flush_send,) = flush_sends
        assert flush_send("held block") is True
        assert messenger.resend_choices == [False]
    finally:
        state.shutdown()


def test_the_antigravity_flush_notes_a_block_it_sent_again_on_the_chat() -> None:
    agent_info = _agent_info(harness=HarnessType.ANTIGRAVITY)
    state = build_test_state(agent_manager=AgentManager.build(WebSocketBroadcaster()))
    seed_agent_state(state.agent_manager, agent_info.id, name=agent_info.name)
    note_hooks: list[Callable[[str, float], None]] = []
    fake_watcher = _fake_watcher(lambda: [], lambda: None)
    fake_watcher.set_flush_hooks = lambda _send, _is_alive, note_resent: note_hooks.append(note_resent)
    try:
        with patch("imbue.chat.state.build_watcher", return_value=fake_watcher):
            state.get_or_create_watcher(agent_info)
        (note_resent,) = note_hooks
        note_resent("held block", 0.0)
        snapshot = state.agent_manager.get_chat_snapshot(agent_info.id)
        assert snapshot is not None
        assert [send.text for send in snapshot.resent_sends] == ["held block"]
    finally:
        state.shutdown()


@pytest.mark.parametrize(
    ("body_fields", "expected_choice"),
    [({}, True), ({"is_single_send": True}, False)],
    ids=["a-plain-send", "a-send-from-a-failure-notice"],
)
def test_only_a_send_from_a_failure_notice_goes_out_once(body_fields: dict[str, bool], expected_choice: bool) -> None:
    agent_info = _agent_info()
    messenger = _ResendChoiceRecordingMngrMessenger()
    _manager, client = _client_over(messenger)
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_info.id}/message", json={"message": "hello", **body_fields})

    assert response.status_code == 200
    assert messenger.resend_choices == [expected_choice]


def test_a_watcher_released_while_it_starts_is_stopped_once_after_its_start() -> None:
    state = build_test_state()
    seed_agent_state(state.agent_manager, "stopped-agent", name="stopped-agent", state="STOPPED")
    calls: list[str] = []

    def start_while_released() -> None:
        calls.append("start")
        state.release_unviewed_stopped_transcripts()
        calls.append("started")

    fake_watcher = _fake_watcher(lambda: [], start_while_released, lambda: calls.append("stop"))
    try:
        with patch("imbue.chat.state.build_watcher", return_value=fake_watcher):
            state.get_or_create_watcher(_agent_info(agent_id="stopped-agent"))

        assert state.watchers == {}
        assert calls == ["start", "started", "stop"]
    finally:
        state.shutdown()


def test_get_events_says_when_part_of_the_chats_history_was_deleted(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """The page can only explain a chat that shows less than it had if the read says so."""
    claude_config_dir = tmp_path / "claude_config"
    agent_state_dir = _track_claude_agent(app, "agent-123", "test-agent", claude_config_dir)
    (claude_config_dir / "projects").mkdir(parents=True)
    (agent_state_dir / "claude_session_id_history").write_text("deleted-session\n")
    raw_copy = agent_state_dir / "logs" / "claude_transcript" / "events.jsonl"
    raw_copy.parent.mkdir(parents=True)
    raw_copy.write_text(json.dumps({"type": "user", "sessionId": "deleted-session"}) + "\n")

    data = client.get("/api/chats/agent-123/events").get_json()
    assert data["events"] == []
    assert data["history_missing"] is True


def test_get_events_caps_initial_load_to_tail(client: FlaskClient, app: Flask, tmp_path: Path) -> None:
    """The no-`before` events response is capped to the most recent N events,
    and older events remain reachable via the `before` backfill branch."""
    claude_config_dir = tmp_path / "claude_config"
    agent_state_dir = _track_claude_agent(app, "agent-123", "test-agent", claude_config_dir)
    projects_dir = claude_config_dir / "projects" / "hash123"
    projects_dir.mkdir(parents=True)

    total_events = _DEFAULT_TAIL_COUNT + 10
    session_id = "test-session-id"
    session_file = projects_dir / f"{session_id}.jsonl"
    session_file.write_text(
        "".join(
            json.dumps(
                {
                    "type": "user",
                    "uuid": f"uuid-{i:03d}",
                    "timestamp": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z",
                    "message": {"role": "user", "content": f"Message {i}"},
                }
            )
            + "\n"
            for i in range(total_events)
        )
    )
    (agent_state_dir / "claude_session_id_history").write_text(f"{session_id}\n")

    response = client.get("/api/chats/agent-123/events")
    assert response.status_code == 200
    body = response.get_json()
    events = body["events"]
    # Only the most recent _DEFAULT_TAIL_COUNT events are returned.
    assert len(events) == _DEFAULT_TAIL_COUNT
    assert events[0]["content"] == f"Message {total_events - _DEFAULT_TAIL_COUNT}"
    assert events[-1]["content"] == f"Message {total_events - 1}"
    # offset + total place the tail window in the full conversation: the first
    # tail event sits at index (total - tail), so offset > 0 tells the client
    # there is older history above to page in.
    assert body["total"] == total_events
    assert body["offset"] == total_events - _DEFAULT_TAIL_COUNT

    # Older events are still reachable by paging backwards from the oldest
    # event in the initial tail.
    oldest_in_tail = events[0]["event_id"]
    backfill = client.get(f"/api/chats/agent-123/events?before={oldest_in_tail}")
    assert backfill.status_code == 200
    backfill_body = backfill.get_json()
    backfill_events = backfill_body["events"]
    assert len(backfill_events) == total_events - _DEFAULT_TAIL_COUNT
    assert backfill_events[0]["content"] == "Message 0"
    assert backfill_events[-1]["content"] == f"Message {total_events - _DEFAULT_TAIL_COUNT - 1}"
    # The page reached the very first event (offset 0 => no more history above).
    assert backfill_body["offset"] == 0
    assert backfill_body["total"] == total_events

    # A jump lands a window at an arbitrary global offset in one request,
    # rather than paging through everything before it.
    jump = client.get("/api/chats/agent-123/events?offset=5&limit=4")
    assert jump.status_code == 200
    jump_body = jump.get_json()
    assert [e["content"] for e in jump_body["events"]] == [f"Message {i}" for i in range(5, 9)]
    assert jump_body["offset"] == 5

    # From that jumped window the client can page *newer* (toward the tail).
    after_id = jump_body["events"][-1]["event_id"]
    forward = client.get(f"/api/chats/agent-123/events?after={after_id}&limit=3")
    assert forward.status_code == 200
    forward_body = forward.get_json()
    assert [e["content"] for e in forward_body["events"]] == [f"Message {i}" for i in range(9, 12)]
    assert forward_body["offset"] == 9

    # A non-positive limit must not defeat the cap (``[-0:]`` would return
    # the whole list); it falls back to the default tail count.
    zero_limit = client.get("/api/chats/agent-123/events?limit=0")
    assert zero_limit.status_code == 200
    assert len(zero_limit.get_json()["events"]) == _DEFAULT_TAIL_COUNT


def test_send_message_success() -> None:
    """Sending a message to a known agent addresses it by id and succeeds."""
    agent_id = "agent-00000000000000000000000000000001"
    agent_info = AgentInfo(
        id=agent_id,
        name="test-agent",
        state="RUNNING",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"})

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    # The endpoint routes through AgentManager.send_message_to_agent, which addresses
    # the agent by id (the live cache supplies the known location as the 3rd arg).
    assert messenger.sent == [(agent_id, "hello")]


def test_a_send_repeated_under_its_id_is_delivered_once() -> None:
    """A page that got no answer sends again under the same id; the chat app answers it without delivering twice."""
    agent_id = "agent-00000000000000000000000000000001"
    agent_info = AgentInfo(
        id=agent_id,
        name="test-agent",
        state="RUNNING",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        first = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello", "message_id": "m-1"})
        repeat = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello", "message_id": "m-1"})
        other = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello", "message_id": "m-2"})

    assert [first.status_code, repeat.status_code, other.status_code] == [200, 200, 200]
    assert repeat.get_json() == first.get_json()
    assert messenger.sent == [(agent_id, "hello"), (agent_id, "hello")]


def test_a_repeat_of_a_refused_send_gets_the_refusal_while_a_plain_send_under_its_id_is_sent_afresh() -> None:
    """The page's repeat (``is_repeat``) of an unconfirmed send must not type it again; the user's Send again does."""
    agent_info = _agent_info()
    agent_id = agent_info.id
    messenger = RecordingMngrMessenger(succeeds=False, failure_kind="submission_unconfirmed")
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    url = f"/api/chats/{agent_id}/message"
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        first = client.post(url, json={"message": "hello", "message_id": "m-1"})
        repeat = client.post(url, json={"message": "hello", "message_id": "m-1", "is_repeat": True})
        assert messenger.sent == [(agent_id, "hello")]
        send_again = client.post(url, json={"message": "hello", "message_id": "m-1"})

    assert [first.status_code, repeat.status_code, send_again.status_code] == [500, 500, 500]
    assert first.get_json()["kind"] == "submission_unconfirmed"
    assert repeat.get_json() == first.get_json()
    assert messenger.sent == [(agent_id, "hello"), (agent_id, "hello")]


def test_a_send_delivered_by_a_second_send_answers_resent() -> None:
    """mngr could not confirm the first send and the chat sent it again, so the page is told, to say so."""
    agent_info = _agent_info()
    messenger = RecordingMngrMessenger(delivery=SendDelivery.RESENT)
    manager, client = _client_over(messenger)
    seed_agent_state(manager, agent_info.id, name=agent_info.name)
    url = f"/api/chats/{agent_info.id}/message"
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(url, json={"message": "hello", "message_id": "m-1"})
        # The page's repeat after a lost answer gets the same answer, so it can say so too.
        repeat = client.post(url, json={"message": "hello", "message_id": "m-1", "is_repeat": True})

    assert response.status_code == 200
    assert response.get_json() == {"status": "resent"}
    assert repeat.get_json() == {"status": "resent"}
    assert messenger.sent == [(agent_info.id, "hello")]
    snapshot = manager.get_chat_snapshot(agent_info.id)
    assert snapshot is not None
    assert [send.text for send in snapshot.resent_sends] == ["hello"]
    # Delivered all the same: kept to be sent again should the agent's process exit before recording it.
    assert [send.text for send in manager._unrecorded_sends_by_agent.get(agent_info.id, [])] == ["hello"]


def test_a_send_to_a_chat_launched_at_sign_in_carries_the_seeded_conversation_once(
    tmp_path: Path, signed_in_account: str
) -> None:
    """The sign-in launch left the seed pending on the record: the message route delivers the first send with
    the seeded conversation ahead of the user's words, and the next send as typed."""
    mngr_binary, _log_path = write_recording_mngr_binary(tmp_path)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=messenger, mngr_binary=mngr_binary, chat_files_root=tmp_path
    )
    # The launch's create runs in the primary agent's work dir, which the isolation fixture only names.
    Path(os.environ["MNGR_AGENT_WORK_DIR"]).mkdir(parents=True, exist_ok=True)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    seeded = manager.seed_chat(
        "Welcome",
        (
            SeedTurn(role=SeedRole.USER, text="Wait.. what is honest software?"),
            SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready."),
        ),
    )
    chat_id = ChatId(seeded.chat_id)
    manager.create_chat("", chat_id=seeded.chat_id)
    wait_until_true(
        lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
    )
    record = manager._chat_record_store.read(chat_id)
    assert record is not None and record.is_seed_pending is True
    member_id = record.agents[-1].agent_id
    member = AgentInfo(
        id=member_id,
        name="Welcome",
        state="RUNNING",
        agent_state_dir=tmp_path / "member",
        claude_config_dir=tmp_path / ".claude",
    )

    with patch("imbue.chat.server._find_active_agent", return_value=member):
        first = client.post(f"/api/chats/{chat_id}/message", json={"message": "1"})
        second = client.post(f"/api/chats/{chat_id}/message", json={"message": "2"})

    assert first.status_code == 200 and second.status_code == 200
    (first_id, carried), (second_id, plain) = messenger.sent
    assert first_id == member_id and second_id == member_id
    assert carried.startswith(f"<{SEED_CONTEXT_TAG}>") and carried.endswith(f"</{SEED_CONTEXT_TAG}>\n1")
    assert "Wait.. what is honest software?" in carried
    assert plain == "2"
    delivered = manager._chat_record_store.read(chat_id)
    assert delivered is not None and delivered.is_seed_pending is False


def test_a_rooms_send_never_carries_the_pending_seed(tmp_path: Path, signed_in_account: str) -> None:
    """A seeded chat that became a room appends the words as typed: a room has no agent to need the seed
    context, and its page shows the seeded conversation as earlier segments; the seed stays pending."""
    mngr_binary, _log_path = write_recording_mngr_binary(tmp_path)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=messenger, mngr_binary=mngr_binary, chat_files_root=tmp_path
    )
    Path(os.environ["MNGR_AGENT_WORK_DIR"]).mkdir(parents=True, exist_ok=True)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    seeded = manager.seed_chat("Welcome", (SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready."),))
    chat_id = ChatId(seeded.chat_id)
    manager.create_chat("", chat_id=seeded.chat_id)
    wait_until_true(
        lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
    )
    record = manager._chat_record_store.read(chat_id)
    assert record is not None and record.is_seed_pending is True
    member_id = record.agents[-1].agent_id
    member = AgentInfo(
        id=member_id,
        name="Welcome",
        state="RUNNING",
        agent_state_dir=tmp_path / "member",
        claude_config_dir=tmp_path / ".claude",
        harness=HarnessType.ROOM,
    )

    with patch("imbue.chat.server._find_active_agent", return_value=member):
        answer = client.post(f"/api/chats/{chat_id}/message", json={"message": "just say hi"})

    assert answer.status_code == 200
    # A room's send is appended to its transcript, as typed: no seed context block ahead of the words.
    transcript = transcript_path(manager._get_agent_state_dir(member_id)).read_text()
    assert '"just say hi"' in transcript
    assert SEED_CONTEXT_TAG not in transcript
    kept = manager._chat_record_store.read(chat_id)
    assert kept is not None and kept.is_seed_pending is True


def _client_with_chat_still_called_chat_n(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_id: str,
    completion: ScriptedOneShotCompletion,
    recurring_chats_store: InMemoryRecurringChatsStore | None = None,
    authors: AuthorStore | None = None,
) -> tuple[FlaskClient, RecordingMngrMessenger, list[tuple[ChatId, str]]]:
    """A client whose chat ``agent_id`` still wears "Chat 4", the messenger its sends reach, and the renames its
    namer makes from what ``completion`` answers. The pointer file and the author annotations are kept in the
    stores given, when they are."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(
        WebSocketBroadcaster(),
        messenger=messenger,
        recurring_chats_store=recurring_chats_store,
    )
    manager.note_agent_list_known()
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id, name="Chat-4", state="RUNNING", labels={"display_name": "Chat 4"}, work_dir=None
        )
    renames: list[tuple[ChatId, str]] = []
    namer = ChatNamer(
        chat_files_root=tmp_path / "chats",
        get_active_agent_info=manager.get_active_agent_info,
        resolve_chat_account_binding=manager.resolve_chat_account_binding,
        show_automatic_title=manager.show_automatic_title,
        clear_automatic_title=manager.clear_automatic_title,
        has_placeholder_name=manager.has_placeholder_name,
        rename_placeholder_named_chat=lambda chat_id, name: (renames.append((chat_id, name)), True)[1],
        build_one_shot_completion=lambda _harness: completion,
        executor=InlineExecutor(),
    )
    client = create_application(
        build_test_state(agent_manager=manager, chat_namer=namer, authors=authors)
    ).test_client()
    return client, messenger, renames


def test_a_message_sent_to_a_chat_still_called_chat_n_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id = "agent-00000000000000000000000000000731"
    completion = ScriptedOneShotCompletion(["Five days in Rome"])
    client, _messenger, renames = _client_with_chat_still_called_chat_n(tmp_path, monkeypatch, agent_id, completion)

    response = client.post(f"/api/chats/{agent_id}/message", json={"message": "Help me plan 5 days in Rome"})

    assert response.status_code == 200
    assert completion.prompts == [chat_naming_prompt("Help me plan 5 days in Rome")]
    assert renames == [(ChatId(agent_id), "Five days in Rome")]


def test_a_dictated_message_names_its_chat_from_the_words_alone_and_reaches_the_agent_with_its_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id = "agent-00000000000000000000000000000738"
    completion = ScriptedOneShotCompletion(["Five days in Rome"])
    client, messenger, renames = _client_with_chat_still_called_chat_n(tmp_path, monkeypatch, agent_id, completion)
    dictated = (
        "Help me plan 5 days in Rome\n\n"
        "<dictation-note>\nSome of this message was dictated, so read it leniently.\n</dictation-note>"
    )

    response = client.post(f"/api/chats/{agent_id}/message", json={"message": dictated})

    assert response.status_code == 200
    assert completion.prompts == [chat_naming_prompt("Help me plan 5 days in Rome")]
    assert renames == [(ChatId(agent_id), "Five days in Rome")]
    assert messenger.sent == [(agent_id, dictated)]


def _client_with_account_labeled_chat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_id: str,
    account_id: str,
    harness: HarnessType = HarnessType.CLAUDE,
) -> tuple[FlaskClient, RecordingMngrMessenger]:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id, name="Chat-7", state="RUNNING", labels={"account": account_id}, work_dir=None, harness=harness
        )
    # A room's send appends to the transcript under its state dir; an agent chat's dir stays absent, since a claude
    # agent whose dir holds no ready marker reads as starting up and a send to it waits.
    if harness is HarnessType.ROOM:
        agent_state_dir(tmp_path, agent_id).mkdir(parents=True, exist_ok=True)
    return create_application(build_test_state(agent_manager=manager)).test_client(), messenger


def test_a_chat_whose_account_was_signed_out_takes_no_more_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id = "agent-00000000000000000000000000000732"
    # The agent's label names an account the index no longer has: it was signed out.
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, "signed-out-account-8812")

    response = client.post(f"/api/chats/{agent_id}/message", json={"message": "are you still there?"})

    assert response.status_code == 409
    assert response.get_json()["kind"] == "account_signed_out"
    assert response.get_json()["user_facing_message"] == (
        "You signed out of the account this chat runs on. Choose a provider to continue it on."
    )
    assert messenger.sent == []


def test_a_room_stamped_with_a_signed_out_accounts_label_still_takes_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A room runs on no account whatever its labels say (the multiplayer spec, section 7.3): the create defaults
    stamped the account's label onto a room created before its create cleared them, and the account signing out
    must not close the room, while an agent chat on the same label is refused."""
    room_id = "agent-00000000000000000000000000000737"
    client, messenger = _client_with_account_labeled_chat(
        tmp_path, monkeypatch, room_id, "signed-out-account-8815", harness=HarnessType.ROOM
    )

    response = client.post(f"/api/chats/{room_id}/message", json={"message": "anyone here?", "message_id": "m-1"})

    assert response.status_code == 200
    assert messenger.sent == []
    events = client.get(f"/api/chats/{room_id}/events").get_json()["events"]
    assert [event["content"] for event in events] == ["anyone here?"]


def test_a_secret_request_notice_still_reaches_a_chat_whose_account_was_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id = "agent-00000000000000000000000000000734"
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, "signed-out-account-8813")
    bridge = state_of(client.application).secret_request_bridge
    assert bridge is not None

    with client.application.app_context():
        bridge.deliver_notice(agent_id, "The secret you asked for is ready.")

    assert messenger.sent == [(agent_id, "The secret you asked for is ready.")]


def test_the_cloud_connections_bridge_sends_through_the_ordinary_send_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The notice answers the agent's own permission request, so it reaches the agent whatever became of its account."""
    agent_id = "agent-00000000000000000000000000000738"
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, "signed-out-account-8816")
    bridge = state_of(client.application).cloud_connections_bridge
    assert bridge is not None

    with client.application.app_context():
        bridge.send(agent_id, "The user chose to enable cloud MCP connections instead.")

    assert messenger.sent == [(agent_id, "The user chose to enable cloud MCP connections instead.")]


def test_the_cloud_connections_bridge_restarts_the_agent_and_hands_back_what_was_queued(client: FlaskClient) -> None:
    agent_info = _agent_info()
    seed_agent_state(state_of(client.application).agent_manager, agent_info.id, name=agent_info.name)
    fake_watcher = _fake_queue_watcher("queued text")
    bridge = state_of(client.application).cloud_connections_bridge
    assert bridge is not None
    blocks: list[str] = []

    def restart_it(current_agent: AgentInfo, restart: Callable[[], str]) -> Response:
        blocks.append(restart())
        return Response(status=204)

    with (
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run,
        patch.object(AgentManager, "reset_activity_state"),
        client.application.app_context(),
    ):
        assert bridge.refuse_restart(agent_info.id, agent_info) is None
        answer = bridge.restarting(agent_info.id, restart_it)

    assert (answer.status_code, blocks) == (204, ["queued text"])
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", agent_info.id, "--restart", "--no-resume"]
    assert fake_watcher.clear_calls == [True]


def test_the_cloud_connections_bridge_refuses_to_restart_the_services_agent(client: FlaskClient) -> None:
    primary = _agent_info(agent_id="services-1", name="system-services", labels={"is_primary": "true"})
    bridge = state_of(client.application).cloud_connections_bridge
    assert bridge is not None

    with client.application.app_context():
        refusal = bridge.refuse_restart(primary.id, primary)

    assert refusal is not None
    assert refusal.status_code == 400


def test_a_rooms_mention_is_refused_by_a_chat_whose_account_was_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id = "agent-00000000000000000000000000000736"
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, "signed-out-account-8814")

    with client.application.app_context():
        delivered = author_prefix("Bob", "Lounge") + "@agent hi"
        refusal = _send_room_mention(ChatId(agent_id), delivered, "m-1")

    assert refusal is not None and "signed out" in refusal
    assert messenger.sent == []


def test_an_unreadable_account_index_does_not_refuse_a_chats_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_id, _account_path = mint_account_dir()
    commit_account(account_id, "openai", "OpenAI")
    # An index written by a newer build is refused as unreadable, which says nothing about this account.
    index_path().write_text(json.dumps({"version": INDEX_VERSION + 1, "accounts": []}))
    agent_id = "agent-00000000000000000000000000000735"
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, account_id)

    response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"})

    assert response.status_code == 200
    assert messenger.sent == [(agent_id, "hello")]


def test_a_chat_on_a_signed_in_account_still_takes_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account_id, _account_path = mint_account_dir()
    commit_account(account_id, "openai", "OpenAI")
    agent_id = "agent-00000000000000000000000000000733"
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, account_id)

    response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"})

    assert response.status_code == 200
    assert messenger.sent == [(agent_id, "hello")]


def test_send_message_to_an_agent_destroyed_mid_send_answers_not_found() -> None:
    """A chat destroyed while a send to it is in flight answers 404, which an in-workspace
    sender (``message_chat.py``) reads as a chat that no longer exists; it reads a 500 as a refusal
    and retries."""
    agent_id = "agent-00000000000000000000000000000003"
    agent_info = _agent_info(agent_id=agent_id, name="destroyed-agent")
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=VanishedAgentMngrMessenger())
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "report"})

    assert response.status_code == 404
    assert response.get_json()["detail"] == f"Chat '{agent_id}' not found"


def test_send_message_to_a_stopped_file_agent_marks_it_alive() -> None:
    """mngr's send auto-starts a stopped claude/pi agent, and the observe stream sees the revival
    only on its full snapshot; a delivered send flips the tracked lifecycle at once, so the UI
    and a handoff's summary wait do not read the agent they just messaged as dead."""
    agent_id = "agent-00000000000000000000000000000002"
    agent_info = AgentInfo(
        id=agent_id,
        name="stopped-agent",
        state="STOPPED",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    seed_agent_state(manager, agent_id, name="stopped-agent", state="STOPPED")
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "wake up"})

    assert response.status_code == 200
    assert messenger.sent == [(agent_id, "wake up")]
    tracked = manager.get_agent_by_id(agent_id)
    assert tracked is not None and tracked.state == "WAITING"


def test_a_message_delivered_to_an_interrupted_agent_ends_its_interrupted_state() -> None:
    """A chat whose process died mid-turn reads interrupted until a message reaches its agent, Resume's or any other."""
    agent_id = "agent-00000000000000000000000000000004"
    agent_info = AgentInfo(
        id=agent_id,
        name="interrupted-agent",
        state="DONE",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    seed_agent_state(manager, agent_id, name="interrupted-agent", state="DONE")
    manager._interrupted_agent_ids.add(agent_id)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(
            f"/api/chats/{agent_id}/message", json={"message": "Please continue where you left off."}
        )

    assert response.status_code == 200
    assert messenger.sent == [(agent_id, "Please continue where you left off.")]
    assert agent_id not in manager._interrupted_agent_ids


def test_a_send_into_a_stopped_room_appends_and_leaves_the_room_stopped(tmp_path: Path) -> None:
    """A room's send appends to its transcript and starts nothing (the multiplayer spec, section 11): the room
    keeps reading as stopped, and its reader is revived by ``mngr message``, the start verb, or boot, not by a page."""
    room_id = "agent-00000000000000000000000000000737"
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger, chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    seed_agent_state(manager, room_id, name="Attic", state="STOPPED", harness=HarnessType.ROOM)
    agent_state_dir(get_host_dir(), room_id).mkdir(parents=True, exist_ok=True)
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    response = client.post(f"/api/chats/{room_id}/message", json={"message": "anyone here?", "message_id": "m-1"})

    assert response.status_code == 200
    assert messenger.sent == []
    events = client.get(f"/api/chats/{room_id}/events").get_json()["events"]
    assert [event["content"] for event in events] == ["anyone here?"]
    tracked = manager.get_agent_by_id(room_id)
    assert tracked is not None and tracked.state == "STOPPED"


class _ReleasingAsEachSendEndsAgentManager(AgentManager):
    """Runs the chat app's release the moment a send's connecting scope ends, as an observe event could."""

    release: Callable[[], None] | None = None

    @contextmanager
    def track_connecting_send(
        self, agent_id: str, message_id: str, text: str
    ) -> Generator[Callable[[bool], None], None, None]:
        with super().track_connecting_send(agent_id, message_id, text) as mark_connecting:
            yield mark_connecting
        if self.release is not None:
            self.release()


def test_a_send_reviving_a_stopped_chat_keeps_the_chats_watcher(tmp_path: Path) -> None:
    agent_id = f"agent-{uuid4().hex}"
    agent_info = _claude_agent_info_with_one_message(tmp_path, agent_id, "STOPPED")
    manager = _ReleasingAsEachSendEndsAgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    seed_agent_state(manager, agent_id, name=agent_id, state="STOPPED")
    state = build_test_state(agent_manager=manager)
    manager.release = state.release_unviewed_stopped_transcripts
    client = create_application(state).test_client()
    try:
        with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
            response = client.post(f"/api/chats/{agent_id}/message", json={"message": "wake up"})

        assert response.status_code == 200
        assert set(state.watchers) == {agent_id}
    finally:
        state.shutdown()


def _send_and_record_connecting_pushes(
    state: str, *, is_ready_marker_written: bool
) -> tuple[int, list[tuple[bool, bool]]]:
    """Send one message to a claude agent in ``state`` and return the response status and every
    ``(is_connecting, is_waking_up)`` the page was pushed for its chat, in order."""
    agent_id = f"agent-{uuid4().hex}"
    state_dir = agent_state_dir(Path(os.environ["MNGR_HOST_DIR"]), agent_id)
    state_dir.mkdir(parents=True)
    if is_ready_marker_written:
        (state_dir / "session_started").touch()
    else:
        # The SessionStart hook of a claude that is still starting writes the marker a moment later.
        threading.Timer(1.0, (state_dir / "session_started").touch).start()
    agent_info = AgentInfo(
        id=agent_id,
        name="claude-agent",
        state=state,
        agent_state_dir=state_dir,
        claude_config_dir=state_dir / ".claude",
    )
    broadcaster = WebSocketBroadcaster()
    manager = AgentManager.build(broadcaster, messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    seed_agent_state(manager, agent_id, name="claude-agent", state=state)
    pushes = broadcaster.register()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello", "message_id": "m-1"})
    return response.status_code, drain_connecting_pushes(pushes, agent_id)


def test_a_send_to_a_claude_agent_still_starting_reads_as_connecting_until_it_resolves() -> None:
    """Claude's launch deletes its ``session_started`` marker and the SessionStart hook writes it
    back, so a running agent without one has not finished starting: the send waits inside mngr
    for the prompt, and the page is told so for exactly that long."""
    status, connecting_pushes = _send_and_record_connecting_pushes("RUNNING", is_ready_marker_written=False)

    assert status == 200
    assert (True, False) in connecting_pushes
    assert connecting_pushes[-1] == (False, False)
    assert (True, True) not in connecting_pushes


def test_a_send_to_a_ready_claude_agent_never_reads_as_connecting() -> None:
    status, connecting_pushes = _send_and_record_connecting_pushes("RUNNING", is_ready_marker_written=True)

    assert status == 200
    assert all(not is_connecting for is_connecting, _is_waking_up in connecting_pushes)


def test_a_send_to_a_stopped_agent_reads_as_waking_up_while_the_send_starts_it() -> None:
    """A stopped agent is started by the send itself, whatever its markers say from its last run."""
    status, connecting_pushes = _send_and_record_connecting_pushes("STOPPED", is_ready_marker_written=True)

    assert status == 200
    assert (True, True) in connecting_pushes
    assert connecting_pushes[-1] == (False, False)


class _FakeCodexLedger(CodexMessageLedger):
    """A stand-in for the live codex ledger the endpoints reach through the agent manager."""

    client: Any = None
    sending: bool = False
    tap: bool = False
    interrupt_block: str = ""
    tap_status: str = "tapped"
    tap_returned_block: str = ""
    sent: list[tuple[str, str | None]] = Field(default_factory=list)
    tap_calls: int = 0

    def send(self, text: str, client_id: str | None = None) -> str:
        self.sent.append((text, client_id))
        return client_id or "cid"

    def is_sending(self) -> bool:
        return self.sending

    def is_tap_available(self) -> bool:
        return self.tap

    def shoulder_tap(self) -> ShoulderTapResult:
        self.tap_calls += 1
        return ShoulderTapResult(status=self.tap_status, returned_block=self.tap_returned_block)

    def interrupt(self) -> str:
        return self.interrupt_block


class _CodexSessionOverFakeLedger(CodexHarnessSession):
    """A codex session whose live ledger is a fake (None = daemon down/starting)."""

    _fake_ledger: _FakeCodexLedger | None

    def ensure_live(self) -> None:
        return None

    def _live_ledger(self) -> CodexMessageLedger | None:
        return self._fake_ledger


def _codex_client(agent_info: AgentInfo) -> FlaskClient:
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    return create_application(build_test_state(agent_manager=manager)).test_client()


def _file_session_for(agent_info: AgentInfo, in_flight: str = "") -> FileHarnessSession:
    """A real FileHarnessSession over inert deps, optionally pre-seeded with an in-flight send."""
    deps = SessionDeps(
        harness=agent_info.harness,
        state_dir=agent_info.agent_state_dir,
        model_state_path=agent_info.agent_state_dir / "model_state.json",
        send_to_harness=lambda text, is_resent_when_unsure: SendOutcome.OK,
        notify_agents_changed=lambda: None,
        is_harness_starting_up=lambda: False,
        is_tracked=lambda: True,
        on_queue_snapshot=lambda snapshot: None,
        on_user_turn=lambda event: None,
        recompute_activity=lambda: None,
        clear_queue_state=lambda: None,
        catalog_options=lambda: (),
        build_interrupter=build_interrupt_to_composer,
        build_shoulder_tap=build_shoulder_tap,
        read_lifecycle_state=lambda: None,
        press_key_reporting_failure=lambda key: None,
    )
    file_session = FileHarnessSession.build(deps)
    if in_flight:
        file_session._sending.record("t-in-flight", in_flight)
    return file_session


def _codex_session_over(ledger: _FakeCodexLedger | None) -> CodexHarnessSession:
    """A codex session whose live ledger is the given fake (None = daemon down/starting)."""
    session = _CodexSessionOverFakeLedger.__new__(_CodexSessionOverFakeLedger)
    session._fake_ledger = ledger
    return session


def _codex_session_down_until_started(ledger: _FakeCodexLedger) -> tuple[CodexHarnessSession, Callable[[], None]]:
    """A codex session whose daemon is down until the returned ``bring_up`` runs (a revive's start)."""
    session = _CodexSessionOverFakeLedger.__new__(_CodexSessionOverFakeLedger)
    session._fake_ledger = None

    def bring_up() -> None:
        session._fake_ledger = ledger

    return session, bring_up


def test_send_message_codex_routes_through_the_ledger(tmp_path: Path) -> None:
    """A codex send is submitted through the live ledger (backend authority), not the mngr send."""
    agent_id = "codex-agent-1"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger()
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hi", "message_id": "m1"})
    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    assert ledger.sent == [("hi", "m1")]


def test_a_send_whose_agent_cannot_be_started_is_not_called_not_ready(tmp_path: Path) -> None:
    """A NOT_READY send first tries to revive the agent the way ``mngr message`` does; when that
    start fails (here: mngr cannot start it), nothing is starting, so the answer is an agent that
    could not be started rather than a wait."""
    agent_id = "codex-agent-2"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    client = _codex_client(agent_info)
    started: list[str] = []

    def failing_start(agent_name: str) -> None:
        started.append(agent_name)
        raise MngrError("no such agent")

    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server.start_agent_for_send", failing_start),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(None)),
    ):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hi"})
    assert response.status_code == 500
    body = response.get_json()
    # Its own kind, apart from mngr's agent_unreachable (a pane that is gone), so the page offers Try again for it.
    assert body["kind"] == "agent_start_failed"
    assert body["user_facing_message"] == "This chat's agent couldn't be started."
    # A start that failed is no ordinary refusal: the page offers help for it.
    assert "routine" not in body
    assert "no such agent" in body["detail"]
    assert started == [agent_info.name]


def test_a_send_whose_daemon_never_comes_up_after_a_start_is_still_waking_up(tmp_path: Path) -> None:
    agent_id = "codex-agent-21"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server._revive_and_retry_send", lambda *args: SendOutcome.NOT_READY),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(None)),
    ):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hi"})
    assert response.status_code == 503
    assert response.get_json()["kind"] == "not_ready"
    assert response.get_json()["user_facing_message"] == "This chat is still waking up."


def test_send_message_codex_revives_a_stopped_agent_then_sends(tmp_path: Path) -> None:
    """A NOT_READY codex send starts the agent and retries, giving codex the same
    "sending the agent a message revives it" invariant the file-session harnesses get
    from mngr's own auto-start."""
    agent_id = "codex-agent-9"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    client = _codex_client(agent_info)
    ledger = _FakeCodexLedger()

    # The daemon is down until the revive starts the agent; the retry then finds the ledger.
    session, bring_up = _codex_session_down_until_started(ledger)

    def fake_start(agent_name: str) -> None:
        bring_up()

    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server.start_agent_for_send", fake_start),
        patch.object(AgentManager, "get_or_create_session", return_value=session),
    ):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hi", "message_id": "m9"})
    assert response.status_code == 200
    assert ledger.sent == [("hi", "m9")]


def test_a_codex_send_with_no_live_connection_reads_as_connecting_while_it_revives(tmp_path: Path) -> None:
    """With no live connection the send first waits on the daemon (here, through a revive), and the
    chat reads as connecting from the start of the send until it resolves."""
    agent_id = f"agent-{uuid4().hex}"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    seed_agent_state(manager, agent_id, name="codex-agent", harness=HarnessType.CODEX)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    ledger = _FakeCodexLedger()
    session, bring_up = _codex_session_down_until_started(ledger)
    is_connecting_at_connect: list[bool] = []
    is_connecting_at_revive: list[bool] = []

    # The first connect attempt runs before the send reports NOT_READY, so this reading is the
    # pre-send check's alone.
    def record_connecting_at_connect() -> None:
        is_connecting_at_connect.append(is_chat_connecting(manager, agent_id))

    def fake_start(agent_name: str) -> None:
        is_connecting_at_revive.append(is_chat_connecting(manager, agent_id))
        bring_up()

    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server.start_agent_for_send", fake_start),
        patch.object(AgentManager, "get_or_create_session", return_value=session),
        patch.object(session, "ensure_live", record_connecting_at_connect),
    ):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hi", "message_id": "m-1"})

    assert response.status_code == 200
    assert ledger.sent == [("hi", "m-1")]
    assert is_connecting_at_connect[0] is True
    assert is_connecting_at_revive == [True]
    assert is_chat_connecting(manager, agent_id) is False


def test_revive_and_retry_send_gives_up_after_the_budget(tmp_path: Path, agent_manager: AgentManager) -> None:
    """A daemon that never comes up keeps the honest NOT_READY after the retry budget --
    the retries are paced by the injected sleep, never a spin."""
    agent_info = _model_agent_info("codex-agent-10", tmp_path, harness=HarnessType.CODEX)
    session = _codex_session_over(None)
    sleeps: list[float] = []
    request_body = SendMessageRequest(message="hi", message_id="m10")

    with patch("imbue.chat.server.start_agent_for_send", lambda name: None):
        outcome = _revive_and_retry_send(
            agent_info, agent_manager, session, request_body, "m10", sleep=sleeps.append, budget_seconds=0.0
        )
    assert outcome is SendOutcome.NOT_READY
    assert sleeps == []


@pytest.mark.parametrize("is_single_send", [False, True], ids=["a-plain-send", "a-send-from-a-failure-notice"])
def test_revive_and_retry_send_keeps_the_senders_choice_on_repeating_it(
    tmp_path: Path, agent_manager: AgentManager, is_single_send: bool
) -> None:
    agent_info = _model_agent_info("codex-agent-11", tmp_path, harness=HarnessType.CODEX)
    session = _codex_session_over(None)
    request_body = SendMessageRequest(message="hi", message_id="m11", is_single_send=is_single_send)

    with (
        patch("imbue.chat.server.start_agent_for_send", lambda name: None),
        patch.object(session, "send", return_value=SendOutcome.OK) as mock_send,
    ):
        outcome = _revive_and_retry_send(agent_info, agent_manager, session, request_body, "m11", sleep=lambda _: None)
    assert outcome is SendOutcome.OK
    mock_send.assert_called_once_with("hi", "m11", not is_single_send)


def test_a_send_delivered_by_a_second_send_on_the_revive_path_is_noted_on_its_chat(tmp_path: Path) -> None:
    agent_id = "codex-agent-12"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    manager, client = _client_over(RecordingMngrMessenger())
    seed_agent_state(manager, agent_id, name=agent_info.name)
    session = _codex_session_over(None)

    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server.start_agent_for_send", lambda name: None),
        patch.object(AgentManager, "get_or_create_session", return_value=session),
        patch.object(session, "is_starting_up", return_value=False),
        patch.object(session, "send", side_effect=[SendOutcome.NOT_READY, SendOutcome.RESENT]),
    ):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hi", "message_id": "m12"})

    assert response.get_json() == {"status": "resent"}
    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    assert [send.text for send in snapshot.resent_sends] == ["hi"]


def test_shoulder_tap_codex_tapped_when_a_message_is_queued(tmp_path: Path) -> None:
    """The codex tap delivers the queue early through the ledger's ``shoulder_tap``."""
    agent_id = "codex-agent-3"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger(tap_status="tapped")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/shoulder-tap-atomic")
    assert response.status_code == 200
    assert response.get_json()["status"] == "tapped"
    assert ledger.tap_calls == 1


def test_shoulder_tap_codex_is_a_benign_200_when_a_send_is_in_flight(tmp_path: Path) -> None:
    """A tap racing an in-flight send is a BENIGN 200 no-op (``send_in_flight``), never a 500 dialog:
    the pushed availability flag already greys the button, so a raced tap just does nothing."""
    agent_id = "codex-agent-4"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger(sending=True, tap_status="send_in_flight")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/shoulder-tap-atomic")
    assert response.status_code == 200
    assert response.get_json()["status"] == "send_in_flight"


def test_shoulder_tap_codex_no_ledger_is_a_noop(tmp_path: Path) -> None:
    agent_id = "codex-agent-5"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(None)),
    ):
        response = client.post(f"/api/chats/{agent_id}/shoulder-tap-atomic")
    assert response.status_code == 200
    assert response.get_json()["status"] == "no_open_turn"


def test_shoulder_tap_codex_resend_failure_hands_the_block_back_to_the_composer(tmp_path: Path) -> None:
    """When the ledger's combined resend fails to submit, the endpoint returns the parked text as a
    composer block (contract A1a) so the frontend places it, rather than swallowing it."""
    agent_id = "codex-agent-8"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger(tap_status="tapped", tap_returned_block="first\nsecond")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/shoulder-tap-atomic")
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "tapped"
    assert body["block"] == "first\nsecond"


def test_drain_to_composer_codex_returns_the_ledger_block(tmp_path: Path) -> None:
    """codex's stop returns exactly the ledger's interrupt block (the non-committed messages)."""
    agent_id = "codex-agent-6"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger(interrupt_block="bring me back to edit")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/drain-to-composer")
    assert response.status_code == 200
    assert response.get_json()["block"] == "bring me back to edit"


_QUEUED_REPORT = (
    f"<{BACKGROUND_TASK_REPORT_TAG}>\n<summary>Wait for the worker (finished)</summary>\n"
    f"Exit code: 0\n</{BACKGROUND_TASK_REPORT_TAG}>"
)


class _RefusingCodexLedger(_FakeCodexLedger):
    """A ledger whose daemon refuses every send."""

    def send(self, text: str, client_id: str | None = None) -> str:
        raise CodexAppServerError("the daemon refused the message")


def test_drain_to_composer_sends_a_queued_report_back_to_the_agent_and_keeps_the_users_text(
    tmp_path: Path,
) -> None:
    """A report is the agent's, not the user's: left in the composer it would never reach the agent."""
    agent_id = "codex-agent-8"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger(interrupt_block=f"fix the header\n\n{_QUEUED_REPORT}")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/drain-to-composer")
    assert response.status_code == 200
    assert response.get_json()["block"] == "fix the header"
    assert [text for text, _client_id in ledger.sent] == [_QUEUED_REPORT]


def test_drain_to_composer_hands_a_report_the_agent_refused_to_the_composer(tmp_path: Path) -> None:
    """The report is the only copy of its command's result, so a failed re-send keeps it in view."""
    agent_id = "codex-agent-9"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _RefusingCodexLedger(interrupt_block=f"fix the header\n{_QUEUED_REPORT}")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/drain-to-composer")
    assert response.status_code == 200
    assert response.get_json()["block"] == f"{_QUEUED_REPORT}\nfix the header"


def test_drain_to_composer_hands_a_report_to_an_agent_destroyed_meanwhile_to_the_composer(tmp_path: Path) -> None:
    """An agent destroyed between the drain and the report's re-send still leaves the user their queued text."""
    agent_id = "codex-agent-10"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    ledger = _FakeCodexLedger(interrupt_block=f"fix the header\n{_QUEUED_REPORT}")
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
        patch(
            "imbue.chat.server._deliver_message",
            side_effect=AgentIdNotFoundError(f"No agent(s) found matching: {agent_id}"),
        ),
    ):
        response = client.post(f"/api/chats/{agent_id}/drain-to-composer")
    assert response.status_code == 200
    assert response.get_json()["block"] == f"{_QUEUED_REPORT}\nfix the header"


def test_drain_to_composer_codex_no_ledger_returns_empty_block(tmp_path: Path) -> None:
    agent_id = "codex-agent-7"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(None)),
    ):
        response = client.post(f"/api/chats/{agent_id}/drain-to-composer")
    assert response.status_code == 200
    assert response.get_json()["block"] == ""


def _model_agent_info(agent_id: str, tmp_path: Path, harness: HarnessType = HarnessType.CLAUDE) -> AgentInfo:
    """An AgentInfo with real (empty) config/state dirs for the given harness."""
    config_dir = tmp_path / "claude_config"
    config_dir.mkdir(exist_ok=True)
    (tmp_path / "state").mkdir(exist_ok=True)
    return AgentInfo(
        id=agent_id,
        name="test-agent",
        state="RUNNING",
        agent_state_dir=tmp_path / "state",
        claude_config_dir=config_dir,
        harness=harness,
    )


def _manager_with_resolver(agent_info: AgentInfo) -> tuple[AgentManager, RecordingMngrMessenger]:
    """A recording-messenger manager for the switch endpoint. The endpoint builds the
    resolver inline from the ``_find_active_agent`` result, so nothing needs pre-seeding here."""
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    return manager, messenger


def test_get_harnesses_lists_the_claude_catalog(client: FlaskClient) -> None:
    """The catalog endpoint serves each harness's static model catalog."""
    response = client.get("/api/harnesses")
    assert response.status_code == 200
    data = response.get_json()
    assert "claude" in data
    claude = data["claude"]
    offered = [option["id"] for option in claude["options"] if option["in_picker"]]
    assert offered == ["fable[1m]", "opus[1m]", "sonnet[1m]", "haiku"]
    # The rest are display-only: served so a live read still resolves, never offered.
    assert any(not option["in_picker"] for option in claude["options"])
    # Each option carries the suffix-free reported id the matcher keys on. Keyed by id
    # rather than by position, so reordering the picker does not break this.
    reported = {option["id"]: option["harness_reported_model_id"] for option in claude["options"]}
    assert reported["fable[1m]"] == "claude-fable-5-2"
    assert reported["opus[1m]"] == "claude-opus-5-5"
    assert reported["sonnet[1m]"] == "claude-sonnet-5-5"
    assert claude["switch_mode"] == "eager_then_reconcile"
    assert claude["powered_by_text"] == ""


def test_get_harnesses_says_which_harnesses_compact_and_whose_interrupt_cancels_a_compaction(
    client: FlaskClient,
) -> None:
    catalog = client.get("/api/harnesses").get_json()
    capabilities = {
        name: (entry["supports_compaction"], entry["can_interrupt_compaction"]) for name, entry in catalog.items()
    }
    assert capabilities.pop("claude") == (True, True)
    assert capabilities.pop("codex") == (True, False)
    assert capabilities.pop("pi-coding") == (True, False)
    assert capabilities
    assert set(capabilities.values()) == {(False, False)}


def test_get_harnesses_includes_every_harness(client: FlaskClient) -> None:
    """Every harness is in the catalog, whatever the user has signed in to.

    A codex or pi agent can exist without any account for it (made by ``mngr create``,
    or left behind after its account was removed), and its model bar resolves against
    this catalog -- so narrowing it to the signed-in harnesses would strand that agent's
    chip on an unrecognized model.
    """
    catalog = client.get("/api/harnesses").get_json()
    assert "claude" in catalog
    assert "codex" in catalog
    # Each carries the name the page shows for it, the same one the account labels use.
    assert {HarnessType(name): entry["label"] for name, entry in catalog.items()} == {
        harness: HARNESS_LABEL[harness] for harness in HarnessType if harness.value in catalog
    }


def test_powered_by_is_empty_for_a_harness_that_declares_no_credit(client: FlaskClient, tmp_path: Path) -> None:
    """Claude declares "" as its credit text, so the endpoint returns it and nothing renders."""
    agent_id = "agent-00000000000000000000000000000010"
    agent_info = _model_agent_info(agent_id, tmp_path)
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.get(f"/api/chats/{agent_id}/powered-by")
    assert response.status_code == 200
    assert response.get_json() == {"label": ""}


def test_powered_by_resolves_the_text_per_harness(client: FlaskClient, tmp_path: Path) -> None:
    """The text is a pure function of the agent's harness, prefix included."""
    agent_id = "agent-00000000000000000000000000000011"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.get(f"/api/chats/{agent_id}/powered-by")
    assert response.status_code == 200
    assert response.get_json() == {"label": "Powered by Codex"}


def test_powered_by_unknown_agent_returns_404(client: FlaskClient) -> None:
    """A provisional chat (not an agent yet) 404s, so the frontend shows no credit."""
    with patch("imbue.chat.server._find_active_agent", return_value=None):
        response = client.get("/api/chats/nonexistent/powered-by")
    assert response.status_code == 404


def test_set_model_switch_sends_claude_commands(tmp_path: Path) -> None:
    """A claude switch sends exactly the axes the client says a click changed.

    The client reports model + effort changed (not fast), so the endpoint sends
    /model + /effort and not /fast.
    """
    agent_id = "agent-00000000000000000000000000000004"
    agent_info = _model_agent_info(agent_id, tmp_path)
    manager, messenger = _manager_with_resolver(agent_info)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(
            f"/api/chats/{agent_id}/model",
            json={
                "model_id": "sonnet[1m]",
                "effort": "high",
                "fast": False,
                "axes": ["model", "effort"],
            },
        )

    assert response.status_code == 200
    assert messenger.sent == [(agent_id, "/model sonnet[1m]"), (agent_id, "/effort high")]


def test_set_model_rejects_unknown_model(tmp_path: Path) -> None:
    """An id outside the catalog is a 400 and no command is sent."""
    agent_id = "agent-00000000000000000000000000000005"
    agent_info = _model_agent_info(agent_id, tmp_path)
    manager, messenger = _manager_with_resolver(agent_info)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_id}/model", json={"model_id": "gpt-4", "effort": "high"})

    assert response.status_code == 400
    assert messenger.sent == []


def test_set_model_rejects_fast_on_a_model_without_fast(tmp_path: Path) -> None:
    """Fast on a model that does not support it is a 400 and no command is sent."""
    agent_id = "agent-00000000000000000000000000000006"
    agent_info = _model_agent_info(agent_id, tmp_path)
    manager, messenger = _manager_with_resolver(agent_info)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(
            f"/api/chats/{agent_id}/model", json={"model_id": "sonnet", "effort": "medium", "fast": True}
        )

    assert response.status_code == 400
    assert messenger.sent == []


def test_set_model_unknown_agent_returns_404(client: FlaskClient) -> None:
    with patch("imbue.chat.server._find_active_agent", return_value=None):
        response = client.post("/api/chats/nonexistent/model", json={"model_id": "sonnet", "effort": "high"})
    assert response.status_code == 404


class _RecordingSwitchClient:
    """A stand-in for the short-lived app-server switch connection: records the settings_update
    kwargs and its close, never touching the pane. ``models`` backs the dynamic model-options fetch."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.closed = False
        self.models: tuple[CodexModel, ...] = ()

    def settings_update(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)

    def model_list(self) -> tuple[CodexModel, ...]:
        return self.models

    def close(self) -> None:
        self.closed = True


def test_set_model_switches_codex_via_thread_settings_update(tmp_path: Path) -> None:
    """Codex switching validates against the per-agent model/list set and applies model + effort +
    fast over thread/settings/update (all three on a model change), not the pane send."""
    agent_id = "agent-00000000000000000000000000000007"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    manager, messenger = _manager_with_resolver(agent_info)
    application = create_application(build_test_state(agent_manager=manager))
    client = application.test_client()
    switch_client = _RecordingSwitchClient()
    # The per-agent option set the endpoint validates against is the ONE reconciled set on the
    # manager (seeded on connect / refreshed by each picker-open); seed it here (no live daemon).
    codex_models = (
        CodexModel.model_validate(
            {
                "id": "gpt-5.6-sol",
                "model": "gpt-5.6-sol",
                "displayName": "GPT-5.6-Sol",
                "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                "serviceTiers": [{"id": "priority"}],
            }
        ),
    )
    manager.get_or_create_session(agent_info).note_offered_options(codex_models_to_options(codex_models))
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.harnesses.codex.model.open_bound_codex_client",
            return_value=switch_client,
        ),
    ):
        response = client.post(
            f"/api/chats/{agent_id}/model",
            json={"model_id": "gpt-5.6-sol", "effort": "high", "fast": False, "axes": ["model", "effort"]},
        )

    assert response.status_code == 200
    # A model switch (re)asserts all three axes over the app-server -- service_tier None clears any
    # stale priority -- and the pane send was never used.
    assert switch_client.calls == [{"model": "gpt-5.6-sol", "effort": "high", "service_tier": None}]
    assert switch_client.closed is True
    assert messenger.sent == []


def test_model_options_returns_full_per_agent_options_for_codex(tmp_path: Path) -> None:
    """The DYNAMIC codex picker gets full per-agent options (from model/list), not just ids."""
    agent_id = "agent-00000000000000000000000000000012"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    manager, _messenger = _manager_with_resolver(agent_info)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    dynamic_client = _RecordingSwitchClient()
    dynamic_client.models = (
        CodexModel.model_validate(
            {
                "id": "gpt-5.6-sol",
                "model": "gpt-5.6-sol",
                "displayName": "GPT-5.6-Sol",
                "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                "serviceTiers": [{"id": "priority"}],
            }
        ),
        CodexModel.model_validate({"id": "gpt-5.2", "model": "gpt-5.2", "displayName": "GPT-5.2"}),
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.harnesses.codex.model.open_bound_codex_client",
            return_value=dynamic_client,
        ),
    ):
        response = client.get(f"/api/chats/{agent_id}/model-options")

    assert response.status_code == 200
    data = response.get_json()
    # The dynamic shape: full options (not the `models` id list).
    assert data["models"] is None
    assert [opt["id"] for opt in data["options"]] == ["gpt-5.6-sol", "gpt-5.2"]
    assert data["options"][0]["supports_fast"] is True
    assert data["options"][1]["supports_fast"] is False


def test_picker_open_reconciles_the_chip_and_switch_model_sets_for_codex(tmp_path: Path) -> None:
    """A codex picker-open fetch (``model/list``) becomes the ONE per-agent set the chip-match and the
    switch-validation ALSO read (D2): after the open, all three agree, and a model the open just
    offered validates on switch."""
    agent_id = "agent-00000000000000000000000000000014"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    manager, messenger = _manager_with_resolver(agent_info)
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    # Before any open, the chip-match and switch-validation sets are unpopulated -- the model below
    # would 400 on a switch.
    assert manager.get_or_create_session(agent_info).switch_options() == ()
    assert _agent_switch_options(manager, agent_info) == ()

    # A fresh picker-open fetch offers a model the sets did not have.
    picker_client = _RecordingSwitchClient()
    picker_client.models = (
        CodexModel.model_validate(
            {
                "id": "gpt-5.6-terra",
                "model": "gpt-5.6-terra",
                "displayName": "GPT-5.6-Terra",
                "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                "serviceTiers": [{"id": "priority"}],
            }
        ),
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.harnesses.codex.model.open_bound_codex_client",
            return_value=picker_client,
        ),
    ):
        options_response = client.get(f"/api/chats/{agent_id}/model-options")
        assert options_response.status_code == 200
        picker_ids = [opt["id"] for opt in options_response.get_json()["options"]]

        # The reconciliation: the picker offer set, the chip-match set, and the switch-validation set
        # are now the SAME set -- the open's fetch updated the one stored per-agent set.
        chip_options = manager.get_or_create_session(agent_info).switch_options()
        assert chip_options != ()
        chip_ids = [opt.id for opt in chip_options]
        switch_ids = [opt.id for opt in _agent_switch_options(manager, agent_info)]
        assert picker_ids == chip_ids == switch_ids == ["gpt-5.6-terra"]

        # The newly-offered model validates on switch (200), applied over thread/settings/update.
        switch_response = client.post(
            f"/api/chats/{agent_id}/model",
            json={
                "model_id": "gpt-5.6-terra",
                "effort": "high",
                "fast": True,
                "axes": ["model", "effort", "fast"],
            },
        )

    assert switch_response.status_code == 200
    assert picker_client.calls == [{"model": "gpt-5.6-terra", "effort": "high", "service_tier": "priority"}]
    assert messenger.sent == []


def test_fast_mode_changes_on_a_codex_chat_whose_effort_was_never_picked(tmp_path: Path) -> None:
    """A codex chat that never picked an effort records none and runs at the model's default. A
    fast-mode change sends that recorded (null) effort with only the fast axis, and must apply."""
    agent_id = "agent-00000000000000000000000000000016"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    manager, _messenger = _manager_with_resolver(agent_info)
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    codex_client = _RecordingSwitchClient()
    codex_client.models = (
        CodexModel.model_validate(
            {
                "id": "gpt-6-sol",
                "model": "gpt-6-sol",
                "displayName": "GPT-6-Sol",
                "defaultReasoningEffort": "medium",
                "supportedReasoningEfforts": [
                    {"reasoningEffort": "low"},
                    {"reasoningEffort": "medium"},
                    {"reasoningEffort": "high"},
                ],
                "serviceTiers": [{"id": "priority"}],
            }
        ),
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.harnesses.codex.model.open_bound_codex_client",
            return_value=codex_client,
        ),
    ):
        assert client.get(f"/api/chats/{agent_id}/model-options").status_code == 200
        response = client.post(
            f"/api/chats/{agent_id}/model",
            json={"model_id": "gpt-6-sol", "effort": None, "fast": False, "axes": ["fast"]},
        )

    assert response.status_code == 200
    assert codex_client.calls == [{"service_tier": None}]


@pytest.mark.parametrize(
    ("harness", "mode", "expected_calls"),
    [
        (HarnessType.CODEX, FastModeMode.ON, [{"service_tier": "priority"}]),
        (HarnessType.CODEX, FastModeMode.AUTO, [{"service_tier": "priority"}]),
        (HarnessType.CODEX, FastModeMode.OFF, []),
        # claude launches fast through the ``fast`` create template, so nothing is switched.
        (HarnessType.CLAUDE, FastModeMode.ON, []),
    ],
)
def test_launch_fast_mode_switches_only_the_fast_axis_of_a_codex_agent_whose_chat_launches_fast(
    harness: HarnessType, mode: FastModeMode, expected_calls: list[dict[str, Any]], tmp_path: Path
) -> None:
    agent_id = "agent-00000000000000000000000000000017"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=harness)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger, chat_files_root=tmp_path / "chats")
    manager.set_fast_mode_state(ChatId(agent_id), ChatFastModeState(mode=mode))
    switch_client = _RecordingSwitchClient()
    try:
        with patch("imbue.chat.harnesses.codex.model.open_bound_codex_client", return_value=switch_client):
            manager.apply_launch_fast_mode(ChatId(agent_id), agent_info)
    finally:
        manager.stop()

    assert switch_client.calls == expected_calls
    assert messenger.sent == []


class _StepRecordingSwitchClient(_RecordingSwitchClient):
    """A switch client that also notes each switch in a log shared with the deliveries, to order them."""

    def __init__(self, steps: list[str]) -> None:
        super().__init__()
        self._steps = steps

    def settings_update(self, **kwargs: Any) -> None:
        super().settings_update(**kwargs)
        self._steps.append(f"switch:{kwargs}")


@pytest.mark.parametrize(
    "model_pick",
    [
        None,
        # A pick the agent refuses leaves the chat on its default model, still at its launch speed.
        ModelPick(model_id="no-such-model", effort=None, fast=False),
    ],
)
def test_a_new_codex_chat_that_launches_fast_is_switched_fast_before_its_first_message(
    model_pick: ModelPick | None, agent_manager: AgentManager, tmp_path: Path
) -> None:
    chat_id = ChatId("codex-chat")
    with agent_manager._lock:
        # The create settles on the pick and account its provisional chat carries.
        agent_manager._provisional_chats[chat_id] = ProvisionalChat(
            chat_id=chat_id, name="Chat 1", account_id="", phase=ProvisionalChatPhase.CREATING, model_pick=model_pick
        )
    agent_manager.set_fast_mode_state(chat_id, ChatFastModeState(mode=FastModeMode.ON))
    steps: list[str] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        steps.append(f"deliver:{text}")
        return SendOutcome.OK

    agent_manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    with patch(
        "imbue.chat.harnesses.codex.model.open_bound_codex_client", return_value=_StepRecordingSwitchClient(steps)
    ):
        agent_manager._run_creation(
            chat_id,
            str(chat_id),
            "test-agent",
            ["true"],
            tmp_path,
            {"display_name": "Chat 1"},
            HarnessType.CODEX,
            first_message=FirstMessage(text="hello", message_id="m-0"),
        )

    assert steps == ["switch:{'service_tier': 'priority'}", "deliver:hello"]


class _FakeCodexConnection:
    """A minimal stand-in for a live ``CodexLiveConnection`` for the connect-seed write-through."""

    def __init__(self, models: tuple[CodexModel, ...]) -> None:
        self.codex_models = models
        self.is_alive = True
        self.ledger = None
        self.connect_timings = CodexConnectTimings(
            connect_seconds=0.0,
            initialize_seconds=0.0,
            thread_resume_seconds=0.0,
            thread_read_seconds=0.0,
            model_list_seconds=0.0,
        )

    def stop(self) -> None:
        pass


def test_codex_connect_seed_persists_the_raw_model_options_sidecar(tmp_path: Path) -> None:
    """The connect-time ``model/list`` seed writes the RAW list through to the codex sidecar (as well
    as the in-memory set), so the chip resolves offline after a restart before the daemon reconnects."""
    agent_id = "agent-00000000000000000000000000000015"
    manager = AgentManager.build(WebSocketBroadcaster())
    # Point the manager's state-dir root at tmp_path so the sidecar write lands in the sandbox.
    manager._host_dir = tmp_path
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id,
            name="seed-agent",
            state="RUNNING",
            labels={},
            work_dir=str(tmp_path / "work"),
            harness=HarnessType.CODEX,
        )
        manager._activity_tracked_agents.add(agent_id)
    models = (
        CodexModel.model_validate(
            {
                "id": "gpt-5.6-terra",
                "model": "gpt-5.6-terra",
                "displayName": "GPT-5.6-Terra",
                "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                "serviceTiers": [{"id": "priority"}],
            }
        ),
    )
    with patch.object(CodexLiveConnection, "build", return_value=_FakeCodexConnection(models)):
        session = manager._build_session(agent_id, HarnessType.CODEX)
        with manager._lock:
            manager._session_by_agent[agent_id] = session
        session.ensure_live()

    state_dir = manager._get_agent_state_dir(agent_id)
    assert read_codex_model_options(get_codex_model_options_path(state_dir)) == models
    in_memory = session.switch_options()
    assert [opt.id for opt in in_memory] == ["gpt-5.6-terra"]


def test_model_options_returns_null_models_for_claude(client: FlaskClient, tmp_path: Path) -> None:
    """A static/catalog-backed harness (claude) returns `models` (null = whole catalog), no options."""
    agent_id = "agent-00000000000000000000000000000013"
    agent_info = _model_agent_info(agent_id, tmp_path)
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.get(f"/api/chats/{agent_id}/model-options")
    assert response.status_code == 200
    data = response.get_json()
    assert data["models"] is None
    assert data["options"] is None


def _manager_with_capturing_prioritizer(writes: list[tuple[int, int]], pids: dict[str, int]) -> AgentManager:
    """An AgentManager whose OOM prioritizer captures its band writes.

    The prioritizer collaborator is swapped for one wired to a fake pid resolver
    and a capturing ``set_adj`` (mirrors how other tests seed ``_agents``), so a
    POST to the presence route drives the real endpoint -> ``record_presence`` ->
    prioritizer -> ``get_chat_ids`` -> ``set_adj`` path without touching
    ``/proc``.
    """
    manager = AgentManager.build(WebSocketBroadcaster())
    manager._oom_prioritizer = ChatOomPrioritizer(
        list_chat_ids=manager.get_chat_ids,
        resolve_pids_by_chat_id=lambda cids: {cid: [pids[cid]] for cid in cids if cid in pids},
        set_adj=lambda pid, adj: (writes.append((pid, adj)), True)[1],
        # No process-start marker in this fake, so the chat's idle time comes from
        # the reported presence alone -- which is what these tests are about.
        resolve_process_started_at=lambda _cid: None,
        presence=manager._presence,
    )
    return manager


def _presence_body(
    state: str, instance_id: str = "page-1", is_focused: bool = False, sequence: int = 1
) -> dict[str, Any]:
    return {
        "instance_id": instance_id,
        "client_id": "client-1",
        "state": state,
        "is_focused": is_focused,
        "sequence": sequence,
    }


def _client_with_tracked_chat(writes: list[tuple[int, int]], agent_id: str, pid: int) -> FlaskClient:
    manager = _manager_with_capturing_prioritizer(writes, pids={agent_id: pid})
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id, name="chat", state="RUNNING", labels={"user_created": "true"}, work_dir=None
        )
    return create_application(build_test_state(agent_manager=manager)).test_client()


def test_presence_endpoint_retags_a_chat_from_the_report() -> None:
    """A visible report flows through to re-tag the reported chat's band."""
    writes: list[tuple[int, int]] = []
    client = _client_with_tracked_chat(writes, "agent-c0ffee", 4242)

    response = client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("visible"))

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    # Open + visible, never messaged -> the open-and-visible chat band.
    assert writes == [
        (
            4242,
            bands.chat_agent_oom_score_adj(
                is_open=True, is_visible=True, recency_rank=None, idle_seconds=0.0, is_mid_turn=False
            ),
        )
    ]


def test_presence_endpoint_closed_report_releases_the_chat() -> None:
    """After a page's ``closed`` report it counts as neither open nor visible, so the chat reads as closed again."""
    writes: list[tuple[int, int]] = []
    client = _client_with_tracked_chat(writes, "agent-c0ffee", 4242)
    client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("hidden"))
    open_adj = writes[-1][1]

    response = client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("closed", sequence=2))

    assert response.status_code == 200
    assert writes[-1][1] > open_adj
    assert writes[-1][1] == bands.chat_agent_oom_score_adj(
        is_open=False, is_visible=False, recency_rank=None, idle_seconds=None, is_mid_turn=False
    )


def test_presence_endpoint_rejects_a_malformed_report() -> None:
    writes: list[tuple[int, int]] = []
    client = _client_with_tracked_chat(writes, "agent-c0ffee", 4242)

    response = client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("gone"))

    assert response.status_code == 400
    assert "detail" in response.get_json()
    assert writes == []


def test_presence_endpoint_refuses_an_id_that_is_not_an_agent_id() -> None:
    writes: list[tuple[int, int]] = []
    client = _client_with_tracked_chat(writes, "agent-c0ffee", 4242)

    response = client.post("/api/chats/not-an-agent/presence", json=_presence_body("visible"))

    assert response.status_code == 404


def test_presence_endpoint_refuses_a_report_that_names_no_page_instance() -> None:
    writes: list[tuple[int, int]] = []
    client = _client_with_tracked_chat(writes, "agent-c0ffee", 4242)

    response = client.post(
        "/api/chats/agent-c0ffee/presence",
        json={"client_id": "client-1", "state": "visible", "is_focused": True, "sequence": 1},
    )

    assert response.status_code == 400
    assert "instance_id" in response.get_json()["detail"]
    assert writes == []


def test_watchers_route_lists_the_pages_shown_and_focused_and_no_other() -> None:
    client = _client_with_tracked_chat([], "agent-c0ffee", 4242)
    client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("visible", "page-shown-blurred"))
    client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("hidden", "page-hidden", is_focused=True))
    assert client.get("/api/chats/agent-c0ffee/watchers").get_json() == {"watched_by": []}

    client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("visible", "page-watching", is_focused=True))
    response = client.get("/api/chats/agent-c0ffee/watchers")

    assert response.status_code == 200
    assert response.get_json() == {"watched_by": ["page-watching"]}
    assert client.get("/api/chats/agent-beef01/watchers").get_json() == {"watched_by": []}


def test_watchers_route_answers_only_loopback_callers() -> None:
    client = _client_with_tracked_chat([], "agent-c0ffee", 4242)

    response = client.get("/api/chats/agent-c0ffee/watchers", environ_base={"REMOTE_ADDR": "10.0.0.7"})

    assert response.status_code == 403


def test_watchers_route_refuses_an_id_that_is_not_an_agent_id() -> None:
    client = _client_with_tracked_chat([], "agent-c0ffee", 4242)

    assert client.get("/api/chats/not-an-agent/watchers").status_code == 404


def test_a_report_that_starts_someone_watching_marks_the_chat_read_in_the_app_once() -> None:
    gateway = RecordingGateway(status=200)
    with serve_app(gateway.application) as served:
        manager = AgentManager.build(
            WebSocketBroadcaster(),
            imbue_studio_gateway=GatewayAccess(
                base_url=served.http_url, password=SecretStr("gateway-password-7731"), permissions_override=None
            ),
        )
        with manager._lock:
            for agent_id in ("agent-c0ffee", "agent-beef01"):
                manager._agents[agent_id] = AgentStateItem(
                    id=agent_id, name=agent_id, state="RUNNING", labels={"user_created": "true"}, work_dir=None
                )
        client = create_application(build_test_state(agent_manager=manager)).test_client()
        try:
            client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("visible", "page-1"))
            client.post(
                "/api/chats/agent-c0ffee/presence",
                json=_presence_body("visible", "page-1", is_focused=True, sequence=2),
            )
            client.post(
                "/api/chats/agent-c0ffee/presence",
                json=_presence_body("visible", "page-1", is_focused=True, sequence=3),
            )
            client.post("/api/chats/agent-c0ffee/presence", json=_presence_body("visible", "page-2", is_focused=True))
            # The calls run one at a time in order, so once this second chat's lands nothing is left for the first.
            client.post("/api/chats/agent-beef01/presence", json=_presence_body("visible", "page-3", is_focused=True))
            wait_for(lambda: len(gateway.received) >= 2, timeout=15.0, error_message="the read calls never arrived")
        finally:
            manager._imbue_studio_notifications.shutdown()

    assert [received.path for received in gateway.received] == [
        "/minds-api-proxy/api/v1/agents/agent-c0ffee/notifications/read",
        "/minds-api-proxy/api/v1/agents/agent-beef01/notifications/read",
    ]


def test_send_records_the_message_for_the_chats_recency() -> None:
    """The send route stamps the chat as just-messaged."""
    writes: list[tuple[int, int]] = []
    agent_id = "agent-c0ffee00000000000000000000c0ffee"
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager._oom_prioritizer = ChatOomPrioritizer(
        list_chat_ids=manager.get_chat_ids,
        resolve_pids_by_chat_id=lambda cids: {cid: [4242] for cid in cids if cid == agent_id},
        set_adj=lambda pid, adj: (writes.append((pid, adj)), True)[1],
        resolve_process_started_at=lambda _cid: None,
    )
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id, name="chat", state="RUNNING", labels={"user_created": "true"}, work_dir=None
        )
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    agent_info = AgentInfo(
        id=agent_id,
        name="chat",
        state="RUNNING",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"})

    assert response.status_code == 200
    assert writes[-1] == (
        4242,
        bands.chat_agent_oom_score_adj(
            is_open=False, is_visible=False, recency_rank=0, idle_seconds=0.0, is_mid_turn=False
        ),
    )


def test_interrupt_agent_returns_404_for_unknown_agent(client: FlaskClient) -> None:
    """Interrupting a nonexistent agent returns 404."""
    with patch("imbue.chat.server._find_active_agent", return_value=None):
        response = client.post("/api/chats/nonexistent/interrupt")
    assert response.status_code == 404


def test_interrupt_agent_success(client: FlaskClient) -> None:
    """Interrupting an agent restarts it via mngr and returns 200."""
    agent_info = AgentInfo(
        id="agent-123",
        name="claude-agent",
        state="RUNNING",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    fake_result = FinishedProcess(
        returncode=0,
        stdout="Restarted agent: claude-agent",
        stderr="",
        command=("mngr", "start", "claude-agent", "--restart", "--no-resume"),
        is_output_already_logged=False,
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.server.run_local_command_modern_version",
            return_value=fake_result,
        ) as mock_run,
        patch.object(AgentManager, "reset_activity_state") as mock_reset,
    ):
        response = client.post("/api/chats/agent-123/interrupt")

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    assert mock_run.call_args.kwargs["command"] == [
        "mngr",
        "start",
        "agent-123",
        "--restart",
        "--no-resume",
    ]
    # After a successful restart the endpoint resets the agent's activity
    # state so the indicator clears instead of staying pinned at THINKING.
    mock_reset.assert_called_once_with("agent-123")


def test_interrupt_agent_rejects_is_primary_agent(client: FlaskClient) -> None:
    """POST /api/chats/<id>/interrupt returns 400 for the services agent.

    Restarting the is_primary agent would stop the workspace services. The chat
    list the app pushes omits such agents; this server-side guard protects direct
    callers.
    """
    services_agent = AgentInfo(
        id="services-1",
        name="system-services",
        state="RUNNING",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
        labels={"is_primary": "true", "workspace": "my-ws"},
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=services_agent),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/services-1/interrupt")

    assert response.status_code == 400
    assert "is_primary" in response.get_json()["detail"]
    # The guard runs before the restart subprocess, so mngr is never invoked.
    mock_run.assert_not_called()


def test_interrupt_agent_returns_500_on_failure(client: FlaskClient) -> None:
    """If the mngr restart command exits non-zero, return 500 with its stderr."""
    agent_info = AgentInfo(
        id="agent-123",
        name="claude-agent",
        state="RUNNING",
        agent_state_dir=Path("/tmp/test"),
        claude_config_dir=Path("/tmp/.claude"),
    )
    fake_result = FinishedProcess(
        returncode=1,
        stdout="",
        stderr="mngr start failed",
        command=("mngr", "start", "claude-agent", "--restart", "--no-resume"),
        is_output_already_logged=False,
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.server.run_local_command_modern_version",
            return_value=fake_result,
        ),
    ):
        response = client.post("/api/chats/agent-123/interrupt")

    assert response.status_code == 500
    assert response.get_json()["detail"] == "Failed to interrupt agent 'claude-agent': mngr start failed"


def _agent_info(
    agent_id: str = "agent-00000000000000000000000000000001",
    name: str = "claude-agent",
    labels: dict[str, str] | None = None,
    harness: HarnessType = HarnessType.CLAUDE,
    agent_state_dir: Path = Path("/tmp/test"),
    claude_config_dir: Path = Path("/tmp/.claude"),
) -> AgentInfo:
    return AgentInfo(
        id=agent_id,
        name=name,
        state="RUNNING",
        agent_state_dir=agent_state_dir,
        claude_config_dir=claude_config_dir,
        labels=labels if labels is not None else {},
        harness=harness,
    )


def _restart_ok() -> FinishedProcess:
    return FinishedProcess(
        returncode=0,
        stdout="Restarted agent: claude-agent",
        stderr="",
        command=("mngr", "start", "claude-agent", "--restart", "--no-resume"),
        is_output_already_logged=False,
    )


def _fake_queue_watcher(
    block: str,
    events: list[dict[str, Any]] | None = None,
    events_after_clear: list[dict[str, Any]] | None = None,
    in_flight_block: str = "",
) -> SimpleNamespace:
    """A stand-in watcher exposing just the queue methods the endpoints call.

    ``clear_calls`` records each ``clear_queue`` invocation so a test can assert
    the tracked set was cleared, without pulling in ``unittest.mock``. ``method_calls``
    records the ordered method names so a test can assert the native overrides refresh
    (``get_all_events``) BEFORE they capture the block (``get_queued_block``). ``events``
    is what ``get_all_events`` returns -- empty by default (pi ignores the value; codex
    reads the turn markers from it), or open/closed-turn markers for a codex drain test.
    ``events_after_clear``, when set, is what ``get_all_events`` returns once ``clear_queue``
    has run -- scripting the patched codex binary's abort landing in the rollout so the
    stop's post-retract marker settle sees the turn end on its first poll.
    """
    clear_calls: list[bool] = []
    method_calls: list[str] = []

    def _clear() -> None:
        method_calls.append("clear_queue")
        clear_calls.append(True)

    def _get_all_events() -> list[dict[str, Any]]:
        method_calls.append("get_all_events")
        if clear_calls and events_after_clear is not None:
            return events_after_clear
        return events if events is not None else []

    def _get_queued_block() -> str:
        method_calls.append("get_queued_block")
        return block

    def _get_in_flight_block() -> str:
        method_calls.append("get_in_flight_block")
        return in_flight_block

    return SimpleNamespace(
        get_all_events=_get_all_events,
        get_queued_block=_get_queued_block,
        get_in_flight_block=_get_in_flight_block,
        clear_queue=_clear,
        clear_calls=clear_calls,
        method_calls=method_calls,
    )


def test_flush_queue_returns_404_for_unknown_agent(client: FlaskClient) -> None:
    with patch("imbue.chat.server._find_active_agent", return_value=None):
        response = client.post("/api/chats/nonexistent/flush-queue")
    assert response.status_code == 404


def test_flush_queue_restarts_and_resends_the_concatenated_block(client: FlaskClient) -> None:
    """Shoulder tap restarts the agent, clears the tracked set, and resends one combined turn."""
    fake_watcher = _fake_queue_watcher("first message\nsecond message")
    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run,
        patch.object(AgentManager, "reset_activity_state"),
        patch.object(AgentManager, "send_message_to_agent", return_value=SendDelivery.DELIVERED) as mock_send,
    ):
        response = client.post("/api/chats/agent-123/flush-queue")

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", _agent_info().id, "--restart", "--no-resume"]
    # Resent as ONE combined turn, in enqueue order.
    assert mock_send.call_count == 1
    assert mock_send.call_args.args[1] == "first message\nsecond message"
    assert fake_watcher.clear_calls == [True]


def test_flush_queue_answers_resent_for_a_block_delivered_by_a_second_send() -> None:
    agent_info = _agent_info()
    manager, client = _client_over(RecordingMngrMessenger(delivery=SendDelivery.RESENT))
    seed_agent_state(manager, agent_info.id, name=agent_info.name)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=_fake_queue_watcher("queued text")),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()),
        patch.object(AgentManager, "reset_activity_state"),
    ):
        response = client.post(f"/api/chats/{agent_info.id}/flush-queue")

    assert response.status_code == 200
    assert response.get_json()["status"] == "resent"
    snapshot = manager.get_chat_snapshot(agent_info.id)
    assert snapshot is not None
    assert [send.text for send in snapshot.resent_sends] == ["queued text"]


def test_flush_queue_is_a_noop_when_the_queue_is_empty(client: FlaskClient) -> None:
    """A flush with nothing queued neither restarts nor resends -- a clean 200."""
    fake_watcher = _fake_queue_watcher("")
    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
        patch.object(AgentManager, "send_message_to_agent") as mock_send,
    ):
        response = client.post("/api/chats/agent-123/flush-queue")

    assert response.status_code == 200
    mock_run.assert_not_called()
    mock_send.assert_not_called()


def test_flush_queue_rejects_is_primary_agent(client: FlaskClient) -> None:
    with (
        patch(
            "imbue.chat.server._find_active_agent",
            return_value=_agent_info(agent_id="services-1", name="system-services", labels={"is_primary": "true"}),
        ),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/services-1/flush-queue")

    assert response.status_code == 400
    assert "is_primary" in response.get_json()["detail"]
    mock_run.assert_not_called()


def test_flush_queue_returns_500_on_restart_failure(client: FlaskClient) -> None:
    fake_watcher = _fake_queue_watcher("queued text")
    failed = FinishedProcess(
        returncode=1,
        stdout="",
        stderr="mngr start failed",
        command=("mngr", "start", "claude-agent", "--restart", "--no-resume"),
        is_output_already_logged=False,
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=failed),
        patch.object(AgentManager, "send_message_to_agent") as mock_send,
    ):
        response = client.post("/api/chats/agent-123/flush-queue")

    assert response.status_code == 500
    # The restart failed, so nothing is resent.
    mock_send.assert_not_called()


@pytest.mark.parametrize(
    ("lifecycle", "body", "expected_status", "is_restart_expected"),
    [
        ("WAITING", {"only_if_idle": True}, 200, True),
        ("RUNNING", {"only_if_idle": True}, 409, False),
        # Without the flag the route is the plain interrupt it always was.
        ("RUNNING", None, 200, True),
    ],
)
def test_interrupt_only_if_idle_restarts_an_idle_chat_and_leaves_a_busy_one(
    client: FlaskClient,
    app: Flask,
    lifecycle: str,
    body: dict[str, bool] | None,
    expected_status: int,
    is_restart_expected: bool,
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    _register_agent(app, agent_id, "claude-agent", lifecycle)

    with patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run:
        response = client.post(f"/api/chats/{agent_id}/interrupt", json=body)

    assert response.status_code == expected_status
    assert mock_run.called is is_restart_expected
    if expected_status == 409:
        assert response.get_json()["busy_with"] == "working"


@pytest.mark.parametrize(
    ("data", "content_type", "expected_status"),
    [
        # A script or curl posting without a JSON content type still gets the busy chat left alone.
        ('{"only_if_idle": true}', "text/plain", 409),
        ('{"only_if_idle": "sometimes"}', "application/json", 400),
        ('{"only_if_idle": true, "force": true}', "application/json", 400),
        ("[]", "application/json", 400),
        ("not json", "application/json", 400),
    ],
)
def test_an_interrupt_body_is_honoured_whatever_its_content_type_and_a_malformed_one_restarts_nothing(
    client: FlaskClient, app: Flask, data: str, content_type: str, expected_status: int
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    _register_agent(app, agent_id, "claude-agent", "RUNNING")

    with patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run:
        response = client.post(f"/api/chats/{agent_id}/interrupt", data=data, content_type=content_type)

    assert response.status_code == expected_status
    mock_run.assert_not_called()


@pytest.mark.parametrize("queued_block", ["first message\nsecond message", ""])
def test_interrupt_keep_queue_restarts_and_resends_what_was_queued(client: FlaskClient, queued_block: str) -> None:
    """Unlike the flush, an empty queue still restarts: the caller asked for the restart itself."""
    fake_watcher = _fake_queue_watcher(queued_block)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run,
        patch.object(AgentManager, "reset_activity_state"),
        patch.object(AgentManager, "send_message_to_agent", return_value=SendDelivery.DELIVERED) as mock_send,
    ):
        response = client.post("/api/chats/agent-123/interrupt", json={"keep_queue": True})

    assert response.status_code == 200
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", _agent_info().id, "--restart", "--no-resume"]
    assert [call.args[1] for call in mock_send.call_args_list] == ([queued_block] if queued_block else [])
    assert fake_watcher.clear_calls == [True]


def test_message_chats_interrupt_asks_for_what_the_interrupt_route_takes(tmp_path: Path) -> None:
    """``message_chat.py --interrupt`` is standard-library only and carries its own copy of the route's
    request and answer; a rename here would leave it dropping the queue of every chat it restarts, or
    restarting them on files it never asked to upgrade."""
    request = InterruptAgentRequest.model_validate(message_chat.interrupt_request(tmp_path))
    assert request.keep_queue is True
    assert request.upgrade_agent_files is True
    answer_fields = AgentFilesInterruptResponse.model_fields
    assert {message_chat.AGENT_FILES_FIELD, message_chat.AGENT_FILES_DETAIL_FIELD} <= set(answer_fields)
    assert set(message_chat.AGENT_FILES_LEFT) == {AgentFilesUpgrade.FAILED, AgentFilesUpgrade.UNSUPPORTED}


_UPGRADE_ARGV: Final = ["mngr", "upgrade", _agent_info().id, "--force", "--format", "jsonl"]
_RESTART_ARGV: Final = ["mngr", "start", _agent_info().id, "--restart", "--no-resume"]


def _upgrade_outcome(event: str, **fields: object) -> str:
    """One line of ``mngr upgrade --format jsonl`` for the ``claude-agent`` agent."""
    return json.dumps({"event": event, "agent_id": "agent-123", "agent_name": "claude-agent", **fields}) + "\n"


class _FakeMngrRuns:
    """Stands in for ``run_local_command_modern_version``: ``mngr upgrade`` answers what a test sets for the agent
    it names, every other command a successful restart; records each command."""

    def __init__(self, upgrades: Mapping[str, FinishedProcess]) -> None:
        self._upgrades = upgrades
        self.commands: list[list[str]] = []

    def __call__(self, **kwargs: Any) -> FinishedProcess:
        command = list(kwargs["command"])
        self.commands.append(command)
        if command[1] == "upgrade":
            return self._upgrades[command[2]]
        return _restart_ok()


def _upgrade_run(stdout: str, returncode: int = 0, stderr: str = "", is_timed_out: bool = False) -> FinishedProcess:
    return FinishedProcess(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        command=tuple(_UPGRADE_ARGV),
        is_timed_out=is_timed_out,
        is_output_already_logged=False,
    )


@pytest.mark.parametrize(
    ("upgrade", "expected_commands", "expected_files", "expected_detail"),
    [
        (
            _upgrade_run(_upgrade_outcome("agent_upgraded", plan="RESTART_IDLE")),
            [_UPGRADE_ARGV],
            AgentFilesUpgrade.UPGRADED,
            "",
        ),
        (
            _upgrade_run(_upgrade_outcome("agent_upgraded", plan="RESTART_INTERRUPTING")),
            [_UPGRADE_ARGV],
            AgentFilesUpgrade.UPGRADED,
            "",
        ),
        (
            _upgrade_run(_upgrade_outcome("agent_upgraded", plan="LEAVE_STOPPED")),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.UPGRADED,
            "",
        ),
        (
            _upgrade_run(_upgrade_outcome("agent_current")),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.CURRENT,
            "",
        ),
        (
            _upgrade_run(
                _upgrade_outcome(
                    "agent_skipped",
                    kind="UNSUPPORTED",
                    detail="agent type 'pi' has no upgrade support; re-create it with "
                    "`mngr create claude-agent --reuse --update`",
                ),
                returncode=9,
            ),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.UNSUPPORTED,
            "agent type 'pi' has no upgrade support",
        ),
        (
            _upgrade_run(
                _upgrade_outcome("agent_skipped", kind="NOT_IDLE", detail="its state could not be read"),
                returncode=9,
            ),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.FAILED,
            "its state could not be read",
        ),
        (
            _upgrade_run(
                _upgrade_outcome("agent_failed", step="SWAP", error_message="disk full")
                + json.dumps({"event": "upgrade_result", "failed_count": 1})
                + "\n",
                returncode=1,
            ),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.FAILED,
            "swap: disk full",
        ),
        (
            _upgrade_run(
                _upgrade_outcome(
                    "agent_failed", step="READY", error_message="Agent did not signal readiness within 45.0s"
                ),
                returncode=1,
            ),
            [_UPGRADE_ARGV],
            AgentFilesUpgrade.UPGRADED,
            "ready: Agent did not signal readiness within 45.0s",
        ),
        (
            _upgrade_run(
                _upgrade_outcome("agent_failed", step="UNLOCK", error_message="connection to the host lost"),
                returncode=1,
            ),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.UPGRADED,
            "unlock: connection to the host lost",
        ),
        (
            _upgrade_run("", returncode=2, stderr="Error: No such command 'upgrade'.\n"),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.FAILED,
            "Error: No such command 'upgrade'.",
        ),
        (
            _upgrade_run("", returncode=-15, is_timed_out=True),
            [_UPGRADE_ARGV, _RESTART_ARGV],
            AgentFilesUpgrade.FAILED,
            "mngr upgrade did not finish within 120 s",
        ),
    ],
    ids=[
        "idle-restarted-on-new-files",
        "busy-restarted-on-new-files",
        "stopped-upgraded-then-started",
        "current",
        "unsupported",
        "state-unreadable",
        "swap-failed",
        "not-ready-after-its-restart",
        "host-lock-lost-after-the-swap",
        "no-upgrade-command",
        "timed-out",
    ],
)
def test_an_interrupt_asked_to_upgrade_the_agent_files_restarts_through_mngr_upgrade_else_as_always(
    client: FlaskClient,
    upgrade: FinishedProcess,
    expected_commands: list[list[str]],
    expected_files: AgentFilesUpgrade,
    expected_detail: str,
) -> None:
    """``mngr upgrade --force`` stops, rewrites and starts the agent under one hold of the host lock; when it
    leaves the agent unrestarted, the plain restart brings it back on the files it has."""
    runs = _FakeMngrRuns({_agent_info().id: upgrade})
    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=runs),
        patch.object(AgentManager, "reset_activity_state") as mock_reset,
    ):
        response = client.post("/api/chats/agent-123/interrupt", json={"upgrade_agent_files": True})

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "ok",
        "agent_files": expected_files.value,
        "agent_files_detail": expected_detail,
    }
    assert runs.commands == expected_commands
    for command in runs.commands:
        assert_mngr_argv_valid(command)
    mock_reset.assert_called_once_with(_agent_info().id)


def test_an_interrupt_whose_restart_fails_after_a_failed_upgrade_answers_500(client: FlaskClient) -> None:
    failed_restart = FinishedProcess(
        returncode=1,
        stdout="",
        stderr="mngr start failed",
        command=tuple(_RESTART_ARGV),
        is_output_already_logged=False,
    )
    runs: list[list[str]] = []

    def run(**kwargs: Any) -> FinishedProcess:
        runs.append(list(kwargs["command"]))
        if kwargs["command"][1] == "upgrade":
            return _upgrade_run(_upgrade_outcome("agent_failed", step="LOCK", error_message="host lock held"), 1)
        return failed_restart

    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=run),
    ):
        response = client.post("/api/chats/agent-123/interrupt", json={"upgrade_agent_files": True})

    assert response.status_code == 500
    assert response.get_json()["detail"] == "Failed to interrupt agent 'claude-agent': mngr start failed"
    assert runs == [_UPGRADE_ARGV, _RESTART_ARGV]


def test_an_interrupt_keeping_the_queue_and_upgrading_the_files_resends_the_queue_and_says_what_it_did(
    client: FlaskClient,
) -> None:
    fake_watcher = _fake_queue_watcher("first message\nsecond message")
    runs = _FakeMngrRuns({_agent_info().id: _upgrade_run(_upgrade_outcome("agent_upgraded", plan="RESTART_IDLE"))})
    with (
        patch("imbue.chat.server._find_active_agent", return_value=_agent_info()),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=runs),
        patch.object(AgentManager, "reset_activity_state"),
        patch.object(AgentManager, "send_message_to_agent", return_value=SendDelivery.DELIVERED) as mock_send,
    ):
        response = client.post(
            "/api/chats/agent-123/interrupt", json={"keep_queue": True, "upgrade_agent_files": True}
        )

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "agent_files": "upgraded", "agent_files_detail": ""}
    assert runs.commands == [_UPGRADE_ARGV]
    assert [call.args[1] for call in mock_send.call_args_list] == ["first message\nsecond message"]
    assert fake_watcher.clear_calls == [True]


@pytest.mark.parametrize("body", [None, {"keep_queue": True}, {"only_if_idle": True}])
def test_an_interrupt_not_asked_to_upgrade_the_files_restarts_as_it_always_has(
    client: FlaskClient, app: Flask, body: dict[str, bool] | None
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    _register_agent(app, agent_id, "claude-agent", "WAITING")
    runs = _FakeMngrRuns({})
    with (
        patch.object(ChatAppState, "get_or_create_watcher", return_value=_fake_queue_watcher("")),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=runs),
    ):
        response = client.post(f"/api/chats/{agent_id}/interrupt", json=body)

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
    assert runs.commands == [["mngr", "start", agent_id, "--restart", "--no-resume"]]


@pytest.mark.parametrize("body", [{"upgrade_agent_files": True}, {"keep_queue": True, "upgrade_agent_files": True}])
def test_an_interrupt_upgrading_the_files_lets_go_of_the_sends_kept_for_resending_throughout(
    app: Flask, client: FlaskClient, body: dict[str, bool]
) -> None:
    agent_info = _agent_info()
    manager = state_of(app).agent_manager
    manager._keep_unrecorded_send(agent_info.id, "what is 5+5?", time.time(), stops_begun_before_send=0)
    letting_go_during_commands: list[bool] = []

    def run(**kwargs: Any) -> FinishedProcess:
        letting_go_during_commands.append(agent_info.id in manager._letting_go_counts_by_agent)
        if kwargs["command"][1] == "upgrade":
            return _upgrade_run(_upgrade_outcome("agent_current"))
        return _restart_ok()

    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=_fake_queue_watcher("")),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=run),
        patch.object(AgentManager, "reset_activity_state"),
    ):
        response = client.post(f"/api/chats/{agent_info.id}/interrupt", json=body)

    assert response.status_code == 200
    assert letting_go_during_commands == [True, True]
    assert manager._unrecorded_sends_by_agent.get(agent_info.id, []) == []


class _TestClientHttp(update_runtime.HttpClient):
    """update-self's HTTP client, answered by this app's test client instead of a socket."""

    def __init__(self, client: FlaskClient) -> None:
        self._client = client

    def get_page(self, url: str, timeout: float) -> update_runtime.FetchedPage | None:
        return self._page_of(self._client.get(urlparse(url).path))

    def post_json(self, url: str, body: Mapping[str, object], timeout: float) -> update_runtime.FetchedPage | None:
        return self._page_of(self._client.post(urlparse(url).path, json=dict(body)))

    @staticmethod
    def _page_of(response: TestResponse) -> update_runtime.FetchedPage:
        return update_runtime.FetchedPage(
            status=response.status_code, body=response.get_data(as_text=True), headers={}
        )


def test_update_selfs_agent_restarts_restart_only_the_idle_chats_this_app_lists(tmp_path: Path) -> None:
    """update-self's restart pass, run against this app: it restarts the idle chat, leaves the busy ones and
    the switching one running and says why, and skips its own chat, a stopped chat, an interrupted chat and a room.

    The pass is standard-library only and reads this app's chat list and interrupt answers from its
    own copies of their wire names, so this is what fails when the two drift apart. With the update's agent
    upgrade off it asks no restart to upgrade an agent's files, so each is the plain restart."""
    app, _log_path = _recording_app(tmp_path)
    manager: AgentManager = state_of(app).agent_manager
    own, idle, working, backgrounded, stopped, interrupted, room = (f"agent-{uuid4().hex}" for _ in range(7))
    _register_agent(app, own, "Chat-own", "WAITING")
    _register_agent(app, idle, "Chat-idle", "WAITING")
    _register_agent(app, working, "Chat-working", "RUNNING")
    _register_agent(app, backgrounded, "Chat-backgrounded", BACKGROUND_LIFECYCLE_STATE)
    _register_agent(app, stopped, "Chat-stopped", "STOPPED")
    _register_agent(app, interrupted, "Chat-interrupted", "DONE")
    manager._interrupted_agent_ids.add(interrupted)
    seed_agent_state(manager, room, name="Lounge", harness=HarnessType.ROOM)
    switching, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)
    workspace = tmp_path / "workspace"
    registry = workspace / APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True)
    registry.write_text('[[apps]]\nname = "chat"\nurl = "http://chat.test"\n')

    with patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run:
        report = update_agent_restarts.restart_idle_agents(
            workspace,
            own,
            set(),
            _TestClientHttp(app.test_client()),
            is_only_out_of_date=False,
            out_of_date_agents=None,
        )

    assert [entry["chat_id"] for entry in report["restarted"]] == [idle]
    assert sorted((entry["chat_id"], entry["busy_with"]) for entry in report["left_running"]) == sorted(
        [
            (working, "working"),
            (backgrounded, "waiting on background work"),
            (switching, "switching to another agent"),
        ]
    )
    assert report["failed"] == []
    assert mock_run.call_count == 1
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", idle, "--restart", "--no-resume"]


def test_update_selfs_restart_of_out_of_date_chats_brings_each_back_on_the_files_this_apps_mngr_writes(
    tmp_path: Path,
) -> None:
    """update-self's restart pass with the agent upgrade on, run against this app: only the chats whose agent
    files mngr would rewrite are restarted, each through ``mngr upgrade`` while it is down, and one whose
    upgrade failed is restarted as always and reported not updated."""
    app, _log_path = _recording_app(tmp_path)
    own, stale, current, stale_busy, failing, pi = (f"agent-{uuid4().hex}" for _ in range(6))
    _register_agent(app, own, "Chat-own", "WAITING")
    _register_agent(app, stale, "Chat-stale", "WAITING")
    _register_agent(app, current, "Chat-current", "WAITING")
    _register_agent(app, stale_busy, "Chat-stale-busy", "RUNNING")
    _register_agent(app, failing, "Chat-failing", "WAITING")
    _register_agent(app, pi, "Chat-pi", "WAITING")
    workspace = tmp_path / "workspace"
    registry = workspace / APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True)
    registry.write_text('[[apps]]\nname = "chat"\nurl = "http://chat.test"\n')
    asked: list[list[str]] = []

    def out_of_date_agents(agent_ids: Sequence[str]) -> set[str]:
        asked.append(list(agent_ids))
        return {own, stale, stale_busy, failing, pi} & set(agent_ids)

    runs = _FakeMngrRuns(
        {
            stale: _upgrade_run(_upgrade_outcome("agent_upgraded", plan="RESTART_IDLE")),
            failing: _upgrade_run(_upgrade_outcome("agent_failed", step="SWAP", error_message="disk full"), 1),
            pi: _upgrade_run(
                _upgrade_outcome("agent_skipped", kind="UNSUPPORTED", detail="agent type 'pi' has no upgrade support"),
                9,
            ),
        }
    )

    with patch("imbue.chat.server.run_local_command_modern_version", side_effect=runs):
        report = update_agent_restarts.restart_idle_agents(
            workspace,
            own,
            set(),
            _TestClientHttp(app.test_client()),
            is_only_out_of_date=True,
            out_of_date_agents=out_of_date_agents,
        )

    assert [sorted(ids) for ids in asked] == [sorted([own, stale, current, stale_busy, failing, pi])]
    assert sorted(entry["chat_id"] for entry in report["restarted"]) == sorted([stale, failing, pi])
    assert [(entry["chat_id"], entry["busy_with"]) for entry in report["left_running"]] == [(stale_busy, "working")]
    assert [(entry["chat_id"], entry["detail"]) for entry in report["not_updated"]] == [(failing, "swap: disk full")]
    assert report["own_chat_out_of_date"] is True
    assert sorted(runs.commands) == sorted(
        [
            ["mngr", "upgrade", stale, "--force", "--format", "jsonl"],
            ["mngr", "upgrade", failing, "--force", "--format", "jsonl"],
            ["mngr", "start", failing, "--restart", "--no-resume"],
            ["mngr", "upgrade", pi, "--force", "--format", "jsonl"],
            ["mngr", "start", pi, "--restart", "--no-resume"],
        ]
    )


@pytest.mark.parametrize("route", ["interrupt", "flush-queue"])
def test_a_restart_route_lets_go_of_the_sends_kept_for_resending(app: Flask, client: FlaskClient, route: str) -> None:
    """Both routes restart the agent on purpose, so what it took before is not sent again when its process ends."""
    agent_info = _agent_info()
    manager = state_of(app).agent_manager
    manager._keep_unrecorded_send(agent_info.id, "what is 5+5?", time.time(), stops_begun_before_send=0)
    letting_go_during_restart: list[bool] = []

    def restart(**_kwargs: Any) -> FinishedProcess:
        letting_go_during_restart.append(agent_info.id in manager._letting_go_counts_by_agent)
        return _restart_ok()

    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=_fake_queue_watcher("queued text")),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=restart),
        patch.object(AgentManager, "reset_activity_state"),
        patch.object(AgentManager, "send_message_to_agent", return_value=SendDelivery.DELIVERED),
    ):
        response = client.post(f"/api/chats/{agent_info.id}/{route}")

    assert response.status_code == 200
    assert letting_go_during_restart == [True]
    kept_texts = [send.text for send in manager._unrecorded_sends_by_agent.get(agent_info.id, [])]
    # The flush sends the drained queue to the restarted agent, which is kept like any other send.
    assert kept_texts == (["queued text"] if route == "flush-queue" else [])


def test_shoulder_tap_atomic_returns_404_for_unknown_agent(client: FlaskClient) -> None:
    with patch("imbue.chat.server._find_active_agent", return_value=None):
        response = client.post("/api/chats/nonexistent/shoulder-tap-atomic")
    assert response.status_code == 404


def test_shoulder_tap_atomic_rejects_non_atomic_harness(client: FlaskClient, tmp_path: Path) -> None:
    """A harness whose catalog reports no native tap gets a 400 with a clear message and no write.

    Every shipping harness supports the atomic tap, so this exercises the defensive branch
    for a hypothetical non-atomic harness by forcing the catalog flag off.
    """
    agent_info = _agent_info(name="codex-agent", harness=HarnessType.CODEX, agent_state_dir=tmp_path)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch(
            "imbue.chat.server.get_catalog",
            return_value=SimpleNamespace(native_atomic_shoulder_tap_possible=False),
        ),
    ):
        response = client.post("/api/chats/agent-123/shoulder-tap-atomic")

    assert response.status_code == 400
    assert "does not support an atomic shoulder tap" in response.get_json()["detail"]


class _FakeClaudeTapWatcher:
    """A claude watcher stand-in for the shoulder-tap arm: scripts the mirror + session growth.

    Records ``clear_queue`` calls (there must be none -- the native tap never clears the mirror).
    """

    def __init__(
        self,
        queue_snapshots: list[list[dict[str, str]]],
        session_file: Path | None = None,
        answer_on_refresh: bool = False,
    ) -> None:
        self._queue_snapshots = queue_snapshots
        self._session_file = session_file
        self._answer_on_refresh = answer_on_refresh
        self._events_calls = 0
        self._queue_calls = 0
        self.clear_calls: list[bool] = []

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        self._events_calls += 1
        if self._answer_on_refresh and self._events_calls == 2 and self._session_file is not None:
            with self._session_file.open("a") as f:
                f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": "ok"}}) + "\n")
        return []

    def get_queued_messages(self) -> list[dict[str, str]]:
        index = min(self._queue_calls, len(self._queue_snapshots) - 1)
        self._queue_calls += 1
        return self._queue_snapshots[index]

    def get_latest_main_session_file(self) -> Path | None:
        return self._session_file

    def clear_queue(self) -> None:
        self.clear_calls.append(True)


def _claude_tap_dirs(tmp_path: Path) -> tuple[Path, Path]:
    """State dir with the active + process-started markers and a config dir with an active binding."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    keybindings = config_dir / "keybindings.json"
    keybindings.write_text(json.dumps({"bindings": [{"context": "Chat", "bindings": {"meta+q": "chat:cancel"}}]}))
    marker = state_dir / "claude_process_started"
    marker.write_text("")
    os.utime(keybindings, (1000, 1000))
    os.utime(marker, (2000, 2000))
    (state_dir / "active").write_text("")
    return state_dir, config_dir


def test_shoulder_tap_atomic_claude_nothing_queued_is_a_noop(client: FlaskClient, tmp_path: Path) -> None:
    """An empty claude mirror short-circuits to nothing_queued, never restarting the agent."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    agent_info = _agent_info(agent_state_dir=state_dir, claude_config_dir=config_dir)
    watcher = _FakeClaudeTapWatcher([[]])
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/agent-123/shoulder-tap-atomic")

    assert response.status_code == 200
    assert response.get_json()["status"] == "nothing_queued"
    mock_run.assert_not_called()
    assert watcher.clear_calls == []


def test_shoulder_tap_atomic_claude_flushed_presses_chord_and_never_restarts(
    client: FlaskClient, tmp_path: Path
) -> None:
    """A claude tap flushes via the meta+q chord (routed through mngr), never restarting or clearing."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    session = tmp_path / "session.jsonl"
    session.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
    agent_id = "agent-00000000000000000000000000000042"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    watcher = _FakeClaudeTapWatcher([[{"queued_id": "q1", "content": "hi"}], []], session, answer_on_refresh=True)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    app = create_application(build_test_state(agent_manager=manager))
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/shoulder-tap-atomic")

    assert response.status_code == 200
    assert response.get_json()["status"] == "tapped"
    # The chord is delivered via mngr's locked keypress -- never a raw restart, never a clear.
    mock_run.assert_not_called()
    assert messenger.pressed == [(agent_id, "M-q")]
    assert watcher.clear_calls == []


def test_shoulder_tap_atomic_claude_no_ops_benignly_when_a_send_is_in_flight(
    client: FlaskClient, tmp_path: Path
) -> None:
    """claude's tap takes the refresh-first mirror read under the same ``message.lock`` a send
    holds: with a send in flight past the bounded wait it flushes nothing -- never pressing the
    chord or clearing the mirror (the codex/pi discipline). But that refusal is a benign 200
    no-op, not a 500: the backend availability flag greys the button whenever a send is in flight,
    so a tap that still races one simply does nothing and the user retaps."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    agent_id = "agent-00000000000000000000000000000042"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    watcher = _FakeClaudeTapWatcher([[{"queued_id": "q1", "content": "hi"}], []])
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    app = create_application(build_test_state(agent_manager=manager))
    with (
        _hold_message_lock(state_dir),
        patch("imbue.chat.harnesses.interrupt.STOP_LOCK_WAIT_SECONDS", 0.1),
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/shoulder-tap-atomic")

    assert response.status_code == 200
    assert response.get_json()["status"] == "send_in_flight"
    # No chord delivered, no restart, no mirror clear: the tap refused cleanly, just without erroring.
    assert messenger.pressed == []
    mock_run.assert_not_called()
    assert watcher.clear_calls == []


def test_shoulder_tap_atomic_writes_sentinel_for_pi(client: FlaskClient, tmp_path: Path) -> None:
    """A pi agent gets one interrupt sentinel appended to its inbox (a JSON object, so the queue
    watcher ignores it), the status is ``tapped``, and the agent is NOT restarted."""
    agent_info = _agent_info(name="pi-agent", harness=HarnessType.PI_CODING, agent_state_dir=tmp_path)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/agent-123/shoulder-tap-atomic")

    assert response.status_code == 200
    assert response.get_json()["status"] == "tapped"
    mock_run.assert_not_called()
    lines = (tmp_path / "pi_inbox").read_text().splitlines()
    assert lines == ['{"minds_interrupt": true}']


def test_shoulder_tap_atomic_rejects_is_primary_agent(client: FlaskClient, tmp_path: Path) -> None:
    agent_info = _agent_info(
        agent_id="services-1",
        name="system-services",
        labels={"is_primary": "true"},
        harness=HarnessType.CODEX,
        agent_state_dir=tmp_path,
    )
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        response = client.post("/api/chats/services-1/shoulder-tap-atomic")

    assert response.status_code == 400
    assert "is_primary" in response.get_json()["detail"]


def test_shoulder_tap_atomic_pi_no_ops_benignly_when_a_send_is_in_flight(client: FlaskClient, tmp_path: Path) -> None:
    """The pi flush writer takes the same ``message.lock`` a send holds: with a send in flight
    past the bounded wait, no sentinel is written -- but that refusal is a benign 200 no-op, not
    a 500. The backend availability flag greys the button whenever a send is in flight, so a tap
    that still races one simply does nothing (the queue is unchanged) and the user retaps."""
    agent_info = _agent_info(name="pi-agent", harness=HarnessType.PI_CODING, agent_state_dir=tmp_path)
    with (
        _hold_message_lock(tmp_path),
        patch("imbue.chat.harnesses.interrupt.STOP_LOCK_WAIT_SECONDS", 0.1),
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
    ):
        response = client.post("/api/chats/agent-123/shoulder-tap-atomic")

    assert response.status_code == 200
    assert response.get_json()["status"] == "send_in_flight"
    # No sentinel written -- the flush refused cleanly, just without erroring.
    assert not (tmp_path / "pi_inbox").exists()


def _fake_claude_interrupt_watcher(
    *,
    block: str,
    queued: list[dict[str, Any]],
    session_file: Path | None = None,
    append_on_second_refresh: str | None = None,
    in_flight_block: str = "",
) -> SimpleNamespace:
    """A claude-shaped watcher stand-in for the stop override: mirror + session + block methods.

    ``get_queued_messages`` drives the empty/non-empty branch; ``get_latest_main_session_file``
    anchors the abort watch. When ``append_on_second_refresh`` is set, that raw line is appended
    to ``session_file`` on the SECOND ``get_all_events`` (the under-lock re-check, after the
    baseline) so the abort watch reads it as post-baseline evidence.
    """
    state = {"events": 0}
    clear_calls: list[bool] = []

    def _get_all_events(session_id: str | None = None) -> list[dict[str, Any]]:
        state["events"] += 1
        if state["events"] == 2 and append_on_second_refresh is not None and session_file is not None:
            with session_file.open("a") as handle:
                handle.write(append_on_second_refresh + "\n")
        return []

    return SimpleNamespace(
        get_all_events=_get_all_events,
        get_queued_messages=lambda: list(queued),
        get_queued_block=lambda: block,
        get_latest_main_session_file=lambda: session_file,
        get_in_flight_block=lambda: in_flight_block,
        clear_queue=lambda: clear_calls.append(True),
        clear_calls=clear_calls,
    )


def test_drain_to_composer_claude_nonempty_queue_delegates_to_base_restart(
    client: FlaskClient, tmp_path: Path
) -> None:
    """A NONEMPTY claude queue keeps the base restart-drain: restart, hand the block back unsent,
    clear the mirror -- a chord there would commit the very messages stop promises to retract."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    agent_info = _agent_info(agent_state_dir=state_dir, claude_config_dir=config_dir)
    fake_watcher = _fake_claude_interrupt_watcher(
        block="edit me before sending", queued=[{"queued_id": "q1", "content": "edit me before sending"}]
    )
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run,
        patch.object(AgentManager, "reset_activity_state"),
        patch.object(AgentManager, "send_message_to_agent") as mock_send,
    ):
        response = client.post("/api/chats/agent-123/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == "edit me before sending"
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", agent_info.id, "--restart", "--no-resume"]
    # The block is handed back, never sent.
    mock_send.assert_not_called()
    assert fake_watcher.clear_calls == [True]


def test_drain_to_composer_claude_empty_queue_uses_the_chord_not_a_restart(tmp_path: Path) -> None:
    """A claude stop mid-turn with NOTHING queued interrupts via the meta+q chord (routed through
    mngr), confirms the abort by the interrupt sentinel, marks the stranded agent idle, and
    returns '' -- never restarting."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    session = tmp_path / "session.jsonl"
    session.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
    agent_id = "agent-00000000000000000000000000000042"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    # The mid-tool sentinel shape (the dominant stop scenario), appended past the baseline.
    sentinel = json.dumps(
        {"type": "user", "message": {"role": "user", "content": "[Request interrupted by user for tool use]"}}
    )
    fake_watcher = _fake_claude_interrupt_watcher(
        block="", queued=[], session_file=session, append_on_second_refresh=sentinel
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    app = create_application(build_test_state(agent_manager=manager))
    idle_marks: list[bool] = []
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
        patch(
            "imbue.chat.harnesses.claude.tap.mark_claude_agent_idle",
            side_effect=lambda *_a, **_k: idle_marks.append(True),
        ),
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == ""
    # Interrupted via the chord (routed through mngr's locked keypress), never a restart.
    mock_run.assert_not_called()
    assert messenger.pressed == [(agent_id, "M-q")]
    # The stranded active marker was cleared via the mngr_claude idle-marking primitive.
    assert idle_marks == [True]
    # Nothing was queued, so the mirror is not cleared here (the chord path leaves it alone).
    assert fake_watcher.clear_calls == []


def test_drain_to_composer_pi_appends_retract_sentinel_and_returns_block(client: FlaskClient, tmp_path: Path) -> None:
    """pi's native override: append the retract sentinel to pi_inbox, hand the block back, and do
    NOT restart the agent."""
    agent_info = _agent_info(name="pi-agent", harness=HarnessType.PI_CODING, agent_state_dir=tmp_path)
    fake_watcher = _fake_queue_watcher("bring me back to edit")
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/agent-123/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == "bring me back to edit"
    # Native retract -> no restart.
    mock_run.assert_not_called()
    lines = (tmp_path / "pi_inbox").read_text().splitlines()
    assert lines == ['{"minds_interrupt_retract": true}']
    assert fake_watcher.clear_calls == [True]
    # pi captures the block via ``get_queued_block``, which refreshes the mirror itself
    # (unlike codex's) -- so the running turn's own initiating message is popped by its own
    # landed leave with no separate refresh-first call.
    assert "get_queued_block" in fake_watcher.method_calls
    assert "get_all_events" not in fake_watcher.method_calls


def test_drain_to_composer_pi_empty_mirror_still_appends_and_returns_empty(
    client: FlaskClient, tmp_path: Path
) -> None:
    """A pi stop mid-turn with nothing queued still writes the retract sentinel (interrupting the
    bare turn) and returns '', still without a restart."""
    agent_info = _agent_info(name="pi-agent", harness=HarnessType.PI_CODING, agent_state_dir=tmp_path)
    fake_watcher = _fake_queue_watcher("")
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/agent-123/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == ""
    mock_run.assert_not_called()
    lines = (tmp_path / "pi_inbox").read_text().splitlines()
    assert lines == ['{"minds_interrupt_retract": true}']
    assert fake_watcher.clear_calls == [True]


def test_drain_to_composer_pi_native_retract_does_not_fold_in_flight_block(
    client: FlaskClient, tmp_path: Path
) -> None:
    """On the native (lock-HELD) retract path pi returns the queued block ALONE and does NOT fold
    the in-flight block, even if the registry reports one. Holding the lock means any send has
    already released it, so a just-parked message is in the queued block already; also folding the
    in-flight block would double-return a message caught in the post-lock-release/pre-commit window
    (in the queued block AND still in the registry). This mirrors claude's held branch."""
    agent_info = _agent_info(name="pi-agent", harness=HarnessType.PI_CODING, agent_state_dir=tmp_path)
    fake_watcher = _fake_queue_watcher("queued only", in_flight_block="must NOT be folded here")
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = client.post("/api/chats/agent-123/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == "queued only"
    mock_run.assert_not_called()
    assert fake_watcher.clear_calls == [True]


def test_drain_to_composer_dispatches_per_harness(tmp_path: Path) -> None:
    """The stop button resolves the interrupt-to-composer implementation from the harness: pi to
    its own native override and claude to its native empty-queue chord override, each plugging in
    without disturbing the others. codex is not here: it is handled directly in the endpoint via
    its live ledger, so it never routes through ``build_interrupt_to_composer``."""
    pi = build_interrupt_to_composer(_agent_info(harness=HarnessType.PI_CODING, agent_state_dir=tmp_path))
    claude = build_interrupt_to_composer(_agent_info(harness=HarnessType.CLAUDE))
    assert isinstance(pi, PiInterruptToComposer)
    assert isinstance(claude, ClaudeInterruptToComposer)


@contextmanager
def _hold_message_lock(agent_state_dir: Path) -> Generator[None, None, None]:
    """Hold the agent's ``message.lock`` through a separate fd, as an in-flight mngr send does,
    so a concurrent stop's bounded acquire fails and it falls back to the restart hammer."""
    lock_path = agent_state_dir / "message.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as other:
        fcntl.flock(other.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(other.fileno(), fcntl.LOCK_UN)


def test_drain_to_composer_pi_falls_back_to_restart_when_a_send_is_in_flight(
    client: FlaskClient, tmp_path: Path
) -> None:
    """A send holding ``message.lock`` blocks pi's native retract past the bounded wait, so the
    stop falls back to the base restart hammer: it restarts and writes NO retract sentinel (which,
    unordered against the in-flight send, could strand that message). The SIGKILL aborts the
    in-flight send before it commits, so its text is FOLDED into the returned block (contract
    Interrupt/A4: return every not-Delivered message) -- queued block first, then the still-in-
    flight send -- rather than being lost."""
    agent_info = _agent_info(name="pi-agent", harness=HarnessType.PI_CODING, agent_state_dir=tmp_path)
    fake_watcher = _fake_queue_watcher("bring me back to edit")
    in_flight_session = _file_session_for(agent_info, in_flight="a message still sending")
    with (
        _hold_message_lock(tmp_path),
        patch("imbue.chat.harnesses.interrupt.STOP_LOCK_WAIT_SECONDS", 0.1),
        patch.object(AgentManager, "get_or_create_session", return_value=in_flight_session),
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run,
        patch.object(AgentManager, "reset_activity_state"),
    ):
        response = client.post("/api/chats/agent-123/drain-to-composer")

    assert response.status_code == 200
    # The queued block leads, the still-in-flight send follows (send order) -- the in-flight
    # message rides the block instead of dying silently with the SIGKILL.
    assert response.get_json()["block"] == "bring me back to edit\na message still sending"
    # The hammer fell: a restart ran, and NO native sentinel was written.
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", agent_info.id, "--restart", "--no-resume"]
    assert not (tmp_path / "pi_inbox").exists()
    assert fake_watcher.clear_calls == [True]


def test_drain_to_composer_claude_falls_back_to_restart_when_a_send_is_in_flight(tmp_path: Path) -> None:
    """A send holding ``message.lock`` past the bounded wait blocks claude's chord path, so the
    stop falls back to the base restart hammer instead of stalling behind the send's turn-confirm:
    it restarts, hands the (empty) block back, and delivers NO chord."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    session = tmp_path / "session.jsonl"
    session.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
    agent_id = "agent-00000000000000000000000000000042"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    fake_watcher = _fake_claude_interrupt_watcher(block="", queued=[], session_file=session)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    app = create_application(build_test_state(agent_manager=manager))
    with (
        _hold_message_lock(state_dir),
        patch("imbue.chat.harnesses.interrupt.STOP_LOCK_WAIT_SECONDS", 0.1),
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as mock_run,
        patch.object(AgentManager, "reset_activity_state"),
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == ""
    # The hammer fell: a restart ran, and NO chord was delivered.
    assert mock_run.call_args.kwargs["command"] == ["mngr", "start", agent_id, "--restart", "--no-resume"]
    assert messenger.pressed == []
    assert fake_watcher.clear_calls == [True]


def test_drain_to_composer_claude_returns_in_flight_send_when_the_lock_stays_held(tmp_path: Path) -> None:
    """A send still in flight when stop fires (message.lock held past the bounded wait) is aborted
    by the hammer and returned to the composer, not lost -- the endpoint hands its text back in the
    block (contract A4/B: return every not-Delivered message)."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    session = tmp_path / "session.jsonl"
    session.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
    agent_id = "agent-00000000000000000000000000000043"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    fake_watcher = _fake_claude_interrupt_watcher(block="", queued=[], session_file=session)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    in_flight_session = manager.get_or_create_session(agent_info)
    assert isinstance(in_flight_session, FileHarnessSession)
    in_flight_session._sending.record("t-in-flight", "message caught mid-send")
    app = create_application(build_test_state(agent_manager=manager))
    with (
        _hold_message_lock(state_dir),
        patch("imbue.chat.harnesses.interrupt.STOP_LOCK_WAIT_SECONDS", 0.1),
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()),
        patch.object(AgentManager, "reset_activity_state"),
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/drain-to-composer")

    assert response.status_code == 200
    # The in-flight send is recovered to the composer instead of dying silently with the SIGKILL.
    assert response.get_json()["block"] == "message caught mid-send"
    assert messenger.pressed == []


def test_get_or_create_watcher_seeds_activity_before_starting_the_watcher() -> None:
    """Transcript-signal seeding runs BEFORE the watcher thread starts.

    The watcher's priming pass can push a replayed queued-message snapshot as
    soon as its thread runs, and the manager's pre-broadcast sweep derives
    activity from the seeded signals -- an unseeded tracker derives IDLE even
    for a live mid-turn agent, so seeding after ``start`` would let that first
    snapshot sweep a genuine queue. ``get_all_events`` reads synchronously, so
    seeding needs no running watcher thread.
    """
    calls: list[str] = []

    def _record_get_all_events() -> list[dict[str, Any]]:
        calls.append("get_all_events")
        return []

    fake_watcher = _fake_watcher(_record_get_all_events, lambda: calls.append("start"))
    state = build_test_state()
    with patch("imbue.chat.state.build_watcher", return_value=fake_watcher):
        state.get_or_create_watcher(_agent_info())

    assert "get_all_events" in calls and "start" in calls
    assert calls.index("get_all_events") < calls.index("start")


def test_create_chat_without_work_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    """Creating a chat agent without a primary agent work dir returns 400."""
    monkeypatch.delenv("MNGR_AGENT_WORK_DIR", raising=False)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    test_client = create_application(build_test_state()).test_client()
    response = test_client.post(
        "/api/chats/create",
        json={"name": "test-chat"},
    )
    assert response.status_code == 400


def test_create_chat_mints_a_numbered_display_name_server_side(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create with no name gets the first free "Chat N", counted against the machine's agents.

    "Chat 1" is a live agent's display label, so the mint lands on "Chat 2"; the response
    carries the pair.
    """
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager
    with agent_manager._lock:
        agent_manager._agents["agent-1"] = AgentStateItem(
            id="agent-1", name="Chat-1", state="RUNNING", labels={"display_name": "Chat 1"}, work_dir=None
        )

    response = client.post("/api/chats/create", json={})

    assert response.status_code == 201
    body = response.get_json()
    assert body["display_name"] == "Chat 2"
    assert body["name"] == "Chat-2"
    assert body["chat_id"]


def test_create_chat_refuses_a_message_beside_a_minted_id(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat minted earlier is launched with the first message it was minted with; a launch that
    names another is refused (400) rather than sent with a message the window never asked for."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1", message="Teach me about Imbue Studio")

    response = client.post("/api/chats/create", json={"chat_id": failed.chat_id, "message": "other"})

    assert response.status_code == 400
    assert "first message" in response.get_json()["detail"]
    failed_proto = agent_manager.get_provisional_chat(failed.chat_id)
    assert failed_proto is not None and failed_proto.message == "Teach me about Imbue Studio"


def _seed_turns() -> tuple[SeedTurn, ...]:
    return (
        SeedTurn(role=SeedRole.USER, text="Wait.. what is honest software?"),
        SeedTurn(role=SeedRole.ASSISTANT, text="Software that works for you."),
    )


def _seeded_chat_id(agent_manager: AgentManager) -> str:
    """A main chat seeded on a conversation, as a workspace made by an earlier Imbue Studio app holds one."""
    return agent_manager.seed_chat(MAIN_CHAT_NAME, _seed_turns()).chat_id


def _first_run_chat_id(agent_manager: AgentManager) -> str:
    """The chat a new workspace opens on at its first boot (``first_boot_welcome.py``)."""
    return agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id


def test_a_seeded_chat_awaiting_its_first_send_reads_its_turns_as_its_transcript(tmp_path: Path) -> None:
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()

    chat_id = _seeded_chat_id(agent_manager)

    provisional = agent_manager.get_provisional_chat(chat_id)
    assert provisional is not None
    assert provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    events = client.get(f"/api/chats/{chat_id}/events").get_json()
    assert events["total"] == 2
    assert [(event["type"], event["source"]) for event in events["events"]] == [
        ("user_message", "seed"),
        ("assistant_message", "seed"),
    ]
    assert events["events"][0]["content"] == "Wait.. what is honest software?"


def test_a_seeded_chat_waiting_for_its_first_send_can_be_renamed_and_deleted_through_its_routes(
    app: Flask, client: FlaskClient
) -> None:
    agent_manager = state_of(app).agent_manager
    chat_id = _seeded_chat_id(agent_manager)

    renamed = client.post(f"/api/chats/{chat_id}/rename", json={"title": "Planning"})
    provisional = agent_manager.get_provisional_chat(chat_id)
    deleted = client.post(f"/api/chats/{chat_id}/destroy")

    assert renamed.status_code == 200
    assert provisional is not None and provisional.name == "Planning"
    assert deleted.status_code == 200
    assert agent_manager.get_provisional_chat(chat_id) is None
    assert client.post(f"/api/chats/{chat_id}/destroy").status_code == 404


def test_a_first_run_chat_owes_the_provider_page_until_the_owner_leaves_it(tmp_path: Path) -> None:
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()
    assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is False

    _first_run_chat_id(agent_manager)
    assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is True

    assert client.post("/api/first-run/provider-step/done").status_code == 200
    assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is False
    assert client.get("/api/first-run/provider-step").get_json() == {"is_pending": False}
    # Finished for good: a manager built over the same files, as after a restart, still reads it finished.
    assert (
        AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path).is_first_run_provider_step_pending()
        is False
    )


def test_a_chat_seeded_on_another_conversation_owes_no_provider_page(tmp_path: Path) -> None:
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()

    _seeded_chat_id(agent_manager)

    assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is False


_SEED_FIRST_MESSAGE = "/install-app https://github.com/example/pantry"


def _seeding_manager(tmp_path: Path) -> tuple[AgentManager, Path]:
    """A manager whose ``mngr`` records its argv, for a seeded chat's launches; and the log it writes."""
    mngr_binary, log_path = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(WebSocketBroadcaster(), mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    # The launch's create runs in the primary agent's work dir, which the isolation fixture only names.
    Path(os.environ["MNGR_AGENT_WORK_DIR"]).mkdir(parents=True, exist_ok=True)
    manager.note_agent_list_known()
    return manager, log_path


def _logged_creates(log_path: Path) -> list[str]:
    if not log_path.exists():
        return []
    return [line for line in log_path.read_text().splitlines() if line.startswith("create ")]


def test_a_seeds_first_message_waits_for_the_sign_in_and_is_sent_by_the_launch_it_makes(tmp_path: Path) -> None:
    """With nothing signed in nothing is launched; the launch the chat's page posts once the user has signed in
    (a create naming the chat, with no message) sends the seed's message, and a second such launch is refused
    rather than sending it again."""
    manager, log_path = _seeding_manager(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    try:
        chat_id = manager.seed_chat(MAIN_CHAT_NAME, _seed_turns(), first_message=_SEED_FIRST_MESSAGE).chat_id

        awaiting = manager.get_provisional_chat(chat_id)
        assert awaiting is not None and awaiting.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert _logged_creates(log_path) == []

        account_id, _ = mint_account_dir()
        commit_account(account_id, "anthropic", "Anthropic")
        launched = client.post("/api/chats/create", json={"chat_id": chat_id, "account_id": account_id})

        assert launched.status_code == 201
        wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")
        (create_line,) = _logged_creates(log_path)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        again = client.post("/api/chats/create", json={"chat_id": chat_id, "account_id": account_id})
        assert again.status_code == 400
        assert len(_logged_creates(log_path)) == 1
    finally:
        manager.stop()


_APP_TURN = SeedTurn(
    role=SeedRole.ASSISTANT, text="**Pantry** is installed in this workspace. Setting it up continues here."
)


def _first_run_chat_with_an_apps_turn(manager: AgentManager, first_message: str) -> str:
    """The first chat of a workspace created with an app, opened on what the installer left for it."""
    return manager.seed_chat(
        MAIN_CHAT_NAME, (*FIRST_RUN_WELCOME, _APP_TURN), first_message=first_message, is_first_run=True
    ).chat_id


def _seeded_texts(client: FlaskClient, chat_id: str) -> list[str]:
    events = client.get(f"/api/chats/{chat_id}/events").get_json()["events"]
    return [event["text"] for event in events if event["type"] == "assistant_message"]


def test_a_first_run_chat_with_an_apps_turn_and_first_message_plays_the_arrival_and_holds_the_message(
    tmp_path: Path, signed_in_account: str
) -> None:
    """A workspace created with an app: the chat opens on the welcome with the app's turn after it and the start
    suggestions under that turn, the provider page is owed, and the first message waits for the launch the owner's
    leaving that page makes, account or no account, which sends it once. A slash command leaves the first
    conversation's tree at its start."""
    manager, log_path = _seeding_manager(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    try:
        chat_id = _first_run_chat_with_an_apps_turn(manager, _SEED_FIRST_MESSAGE)

        assert _seeded_texts(client, chat_id) == [*(turn.text for turn in FIRST_RUN_WELCOME), _APP_TURN.text]
        suggestions = manager.get_chat_suggestions(ChatId(chat_id))
        assert suggestions is not None
        assert suggestions.after_event_id == seed_event_id(ChatId(chat_id), len(FIRST_RUN_WELCOME))
        assert client.get("/api/accounts").get_json()["is_first_run_provider_step_pending"] is True
        chat_dir = tmp_path / "chats" / chat_id
        assert (chat_dir / SEED_FIRST_MESSAGE_FILENAME).read_text() == _SEED_FIRST_MESSAGE
        awaiting = manager.get_provisional_chat(chat_id)
        assert awaiting is not None and awaiting.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert _logged_creates(log_path) == []

        assert client.post("/api/first-run/provider-step/done").status_code == 200
        wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")

        (create_line,) = _logged_creates(log_path)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        assert manager.get_first_run_tree_step(ChatId(chat_id)) is FirstRunTreeStep.START
        again = client.post("/api/chats/create", json={"chat_id": chat_id, "account_id": signed_in_account})
        assert again.status_code == 400
        assert len(_logged_creates(log_path)) == 1
    finally:
        manager.stop()


def test_a_first_run_chats_first_message_is_sent_by_the_sign_in_when_the_provider_page_was_skipped(
    tmp_path: Path,
) -> None:
    manager, log_path = _seeding_manager(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    try:
        chat_id = _first_run_chat_with_an_apps_turn(manager, _SEED_FIRST_MESSAGE)
        assert client.post("/api/first-run/provider-step/done").status_code == 200
        assert _logged_creates(log_path) == []

        account_id, _ = mint_account_dir()
        commit_account(account_id, "anthropic", "Anthropic")
        launched = client.post("/api/chats/create", json={"chat_id": chat_id, "account_id": account_id})

        assert launched.status_code == 201
        wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")
        (create_line,) = _logged_creates(log_path)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
    finally:
        manager.stop()


def test_a_first_run_chat_with_a_turn_and_no_first_message_launches_its_agent_with_nothing_to_say(
    tmp_path: Path, signed_in_account: str
) -> None:
    """A turn alone: the arrival plays with the turn after the welcome, and the launch the owner's leaving the
    provider page makes brings no message, as for any first run."""
    manager, log_path = _seeding_manager(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    try:
        chat_id = _first_run_chat_with_an_apps_turn(manager, "")

        assert _seeded_texts(client, chat_id) == [*(turn.text for turn in FIRST_RUN_WELCOME), _APP_TURN.text]
        assert not (tmp_path / "chats" / chat_id / SEED_FIRST_MESSAGE_FILENAME).exists()
        assert client.post("/api/first-run/provider-step/done").status_code == 200
        wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")
        (create_line,) = _logged_creates(log_path)
        assert "--message" not in create_line
        assert manager.get_first_run_tree_step(ChatId(chat_id)) is FirstRunTreeStep.START
    finally:
        manager.stop()


def test_a_first_run_chats_first_message_in_words_moves_the_first_conversations_tree(
    tmp_path: Path, signed_in_account: str
) -> None:
    """The message is sent as the user's own, so it answers the welcome as a message they sent would: anything
    but the ideas suggestion ends the tree, and the first-run skill's note rides it with the seeded conversation."""
    manager, log_path = _seeding_manager(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    try:
        chat_id = manager.seed_chat(
            MAIN_CHAT_NAME, FIRST_RUN_WELCOME, first_message="Set up the pantry app", is_first_run=True
        ).chat_id
        assert manager.get_first_run_tree_step(ChatId(chat_id)) is FirstRunTreeStep.START

        assert client.post("/api/first-run/provider-step/done").status_code == 200
        wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")

        assert manager.get_first_run_tree_step(ChatId(chat_id)) is FirstRunTreeStep.DONE
        (create_line,) = _logged_creates(log_path)
        assert "first-run-onboarding" in create_line
        assert create_line.endswith("Set up the pantry app")
    finally:
        manager.stop()


def test_an_empty_chat_list_gets_one_chat_awaiting_its_first_send(tmp_path: Path) -> None:
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()

    first = client.post("/api/chats/awaiting")
    second = client.post("/api/chats/awaiting")

    assert first.status_code == 200
    assert second.get_json() == first.get_json()
    provisional = agent_manager.get_provisional_chat(first.get_json()["chat_id"])
    assert provisional is not None
    assert provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    assert provisional.account_id == ""
    assert list(tmp_path.iterdir()) == []


def test_an_empty_chat_list_chat_is_refused_until_the_agent_list_is_known() -> None:
    client = create_application(build_test_state()).test_client()
    assert client.post("/api/chats/awaiting").status_code == 503


def test_the_chat_settings_read_as_the_defaults_and_are_replaced_whole(client: FlaskClient) -> None:
    assert client.get("/api/settings").get_json() == {
        "settings": {
            "fast_mode_default": "off",
            "fast_mode_turn_limit": 2,
            "is_fast_mode_notice_shown": False,
            "autocompact_default": True,
            "is_autocompact_notice_shown": False,
            "is_next_step_suggestions_enabled": True,
            "is_new_chat_suggestions_enabled": True,
            "is_picker_send_hint_shown": False,
        }
    }

    replacement = {
        "fast_mode_default": "on",
        "fast_mode_turn_limit": 2,
        "is_fast_mode_notice_shown": True,
        "autocompact_default": False,
        "is_autocompact_notice_shown": True,
        "is_next_step_suggestions_enabled": False,
        "is_new_chat_suggestions_enabled": False,
        "is_picker_send_hint_shown": True,
    }
    response = client.put("/api/settings", json=replacement)

    assert response.status_code == 200
    assert client.get("/api/settings").get_json() == {"settings": replacement}


def test_a_settings_write_carrying_a_field_the_settings_do_not_hold_is_taken_without_it(client: FlaskClient) -> None:
    """A writer that knows a field this app does not must not have its whole write refused for it."""
    whole = client.put(
        "/api/settings",
        json={"fast_mode_turn_limit": 5, "is_some_other_suggestions_enabled": False},
    )
    partial = client.put(
        "/api/settings/suggestions",
        json={"is_some_other_suggestions_enabled": False, "is_new_chat_suggestions_enabled": False},
    )

    assert whole.status_code == 200
    assert partial.status_code == 200
    settings = client.get("/api/settings").get_json()["settings"]
    assert "is_some_other_suggestions_enabled" not in settings
    assert settings["fast_mode_turn_limit"] == 5
    assert settings["is_new_chat_suggestions_enabled"] is False
    assert partial.get_json() == {"settings": settings}


def test_the_chat_settings_refuse_a_turn_limit_below_one_and_an_unknown_mode(client: FlaskClient) -> None:
    assert client.put("/api/settings", json={"fast_mode_turn_limit": 0}).status_code == 400
    assert client.put("/api/settings", json={"fast_mode_default": "sometimes"}).status_code == 400
    assert client.get("/api/settings").get_json()["settings"]["fast_mode_turn_limit"] == 2


def test_the_suggestion_switches_are_changed_one_at_a_time_and_every_other_setting_is_left(
    client: FlaskClient,
) -> None:
    """A strip's disable link and the Imbue Studio app name only the switch they mean to change, so neither
    resets a setting the other wrote, nor one a writer of the whole settings wrote."""
    client.put("/api/settings", json={"fast_mode_default": "auto", "fast_mode_turn_limit": 5})

    response = client.put("/api/settings/suggestions", json={"is_new_chat_suggestions_enabled": False})

    expected = {
        "fast_mode_default": "auto",
        "fast_mode_turn_limit": 5,
        "is_fast_mode_notice_shown": False,
        "autocompact_default": True,
        "is_autocompact_notice_shown": False,
        "is_next_step_suggestions_enabled": True,
        "is_new_chat_suggestions_enabled": False,
        "is_picker_send_hint_shown": False,
    }
    assert response.status_code == 200
    assert response.get_json() == {"settings": expected}
    assert client.get("/api/settings").get_json() == {"settings": expected}

    # A second writer changes another switch; a null and an absent switch both stay as they are.
    second = client.put(
        "/api/settings/suggestions",
        json={"is_next_step_suggestions_enabled": False, "is_new_chat_suggestions_enabled": None},
    )

    expected = {**expected, "is_next_step_suggestions_enabled": False}
    assert second.get_json() == {"settings": expected}
    assert client.put("/api/settings/suggestions", json={}).get_json() == {"settings": expected}
    # The path that changes the switches also reads them, which is where the shell's workspace routes ask.
    assert client.get("/api/settings/suggestions").get_json() == {"settings": expected}
    back_on = client.put("/api/settings/suggestions", json={"is_new_chat_suggestions_enabled": True})
    assert back_on.get_json() == {"settings": {**expected, "is_new_chat_suggestions_enabled": True}}


def test_the_suggestion_switches_refuse_a_value_that_is_no_switch_and_leave_a_setting_that_is_not_theirs(
    client: FlaskClient,
) -> None:
    before = client.get("/api/settings").get_json()

    assert (
        client.put("/api/settings/suggestions", json={"is_new_chat_suggestions_enabled": "sometimes"}).status_code
        == 400
    )
    assert client.put("/api/settings/suggestions", json=[True]).status_code == 400
    # A setting that is no switch is not this route's to change: it is dropped, and the answer is the settings.
    not_a_switch = client.put("/api/settings/suggestions", json={"fast_mode_turn_limit": 9})
    assert not_a_switch.status_code == 200
    assert not_a_switch.get_json() == before
    assert client.get("/api/settings").get_json() == before


def test_a_settings_change_through_either_route_is_pushed_to_every_page(app: Flask, client: FlaskClient) -> None:
    """A strip switched off on one page goes at once on every other: each page reads the settings again."""
    pushes = state_of(app).broadcaster.register()

    client.put("/api/settings/suggestions", json={"is_next_step_suggestions_enabled": False})
    assert drain_pushes(pushes) == [{"type": "settings_updated"}]

    client.put("/api/settings", json={"fast_mode_turn_limit": 3})
    assert drain_pushes(pushes) == [{"type": "settings_updated"}]

    # A refused change and a read change nothing, so nothing is pushed.
    client.put("/api/settings/suggestions", json={"is_next_step_suggestions_enabled": "sometimes"})
    client.put("/api/settings", json={"fast_mode_turn_limit": 0})
    client.get("/api/settings")
    client.get("/api/settings/suggestions")
    assert drain_pushes(pushes) == []


_ALL_NEW_CHAT_SUGGESTIONS = [
    {"suggestion_id": "build_app", "label": "Build an app", "action": "build_app_request", "is_recommended": False},
    {
        "suggestion_id": "connect_data",
        "label": "Connect your data",
        "action": "connect_data_request",
        "is_recommended": False,
    },
    {
        "suggestion_id": "phone_access",
        "label": "Access Studio on mobile",
        "action": "phone_access",
        "is_recommended": False,
    },
    {
        "suggestion_id": "new_chat",
        "label": "Work in parallel",
        "action": "new_chat_coach",
        "is_recommended": False,
    },
]


def _get_new_chat_suggestions(
    client: FlaskClient, chat_id: str | None = None, headers: dict[str, str] | None = None
) -> Any:
    query = {} if chat_id is None else {"chat_id": chat_id}
    return client.get("/api/suggestions/new-chat", query_string=query, headers=headers)


def _offered_new_chat_ids(client: FlaskClient, chat_id: str | None = None) -> list[str]:
    response = _get_new_chat_suggestions(client, chat_id)
    assert response.status_code == 200
    return [suggestion["suggestion_id"] for suggestion in response.get_json()["suggestions"]]


def test_the_new_chat_route_offers_everything_not_yet_done_but_the_tour_whether_or_not_the_tour_ran(
    client: FlaskClient,
) -> None:
    """A workspace with no first conversation under way whose owner has done none of it is offered every item but
    the tour, in their fixed order: the tour is the checklist's and the launcher's to offer, and whether it ran
    holds nothing back there."""
    before_the_tour = _get_new_chat_suggestions(client)

    mark(Marker.TOUR_FINISHED)
    after_the_tour = _get_new_chat_suggestions(client)

    assert before_the_tour.status_code == 200
    assert before_the_tour.get_json() == {"suggestions": _ALL_NEW_CHAT_SUGGESTIONS}
    assert after_the_tour.status_code == 200
    assert after_the_tour.get_json() == {"suggestions": _ALL_NEW_CHAT_SUGGESTIONS}


def test_the_new_chat_route_drops_each_suggestion_as_its_marker_is_set(client: FlaskClient) -> None:
    mark(Marker.PHONE_LAYOUT_USED)
    assert _offered_new_chat_ids(client) == ["build_app", "connect_data", "new_chat"]
    mark(Marker.SECOND_CHAT_STARTED)
    assert _offered_new_chat_ids(client) == ["build_app", "connect_data"]
    mark(Marker.PERMISSION_REQUEST_FILED)
    assert _offered_new_chat_ids(client) == ["build_app"]
    # A build started just now holds the last one back.
    mark(Marker.APP_BUILD_STARTED)
    assert _offered_new_chat_ids(client) == []


def test_the_new_chat_route_stops_suggesting_an_app_once_the_user_has_built_one(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registry is read against the workspace the app runs in: a registered package the root project does not
    list as its own is the user's app, and the template's own apps are not."""
    workspace = tmp_path / "workspace"
    write_workspace_with_a_user_built_app(workspace)
    monkeypatch.chdir(workspace)
    registry = Path(os.environ["MINDS_APPS_FILE"])

    write_plain_app_registry(registry, "chat")
    with_the_templates_apps = _offered_new_chat_ids(client)
    write_plain_app_registry(registry, "chat", "todo-list")
    with_a_built_app = _offered_new_chat_ids(client)

    assert with_the_templates_apps == ["build_app", "connect_data", "phone_access", "new_chat"]
    assert with_a_built_app == ["connect_data", "phone_access", "new_chat"]


def test_the_new_chat_route_offers_a_visitor_nothing(client: FlaskClient) -> None:
    visitors = _get_new_chat_suggestions(client, headers=_identity_header(_VISITOR))
    owners = _get_new_chat_suggestions(client, headers=_identity_header(RequestIdentity(owner=True)))

    assert visitors.status_code == 200
    assert visitors.get_json() == {"suggestions": []}
    assert owners.get_json() == {"suggestions": _ALL_NEW_CHAT_SUGGESTIONS}


def test_new_chat_suggestions_are_switched_off_by_their_own_switch_alone(client: FlaskClient) -> None:
    client.put("/api/settings/suggestions", json={"is_new_chat_suggestions_enabled": False})
    assert _offered_new_chat_ids(client) == []

    # The next-step switch is another strip's.
    client.put(
        "/api/settings/suggestions",
        json={"is_new_chat_suggestions_enabled": True, "is_next_step_suggestions_enabled": False},
    )
    assert len(_offered_new_chat_ids(client)) == 4


def test_the_new_chat_route_offers_nothing_in_any_chat_while_the_first_conversation_follows_its_tree_before_any_tour(
    app: Flask, client: FlaskClient
) -> None:
    """While the workspace's first conversation follows its tree and no tour has finished, the scripted start is the
    onboarding under way: no chat, a chat the app does not know yet included, is offered things to try. Once the
    tree is done, every chat is, the first-run chat too."""
    manager = state_of(app).agent_manager
    first_run_chat_id = _first_run_chat_id(manager)
    assert manager.get_first_run_tree_step(ChatId(first_run_chat_id)) is FirstRunTreeStep.START

    for chat_ref in (first_run_chat_id, f"agent-{uuid4().hex}", "", "../../etc", None):
        assert _offered_new_chat_ids(client, chat_ref) == []

    write_first_run_tree(manager._chat_files_root / first_run_chat_id, FirstRunTreeStep.IDEAS, is_tour_asked=False)
    assert _offered_new_chat_ids(client, f"agent-{uuid4().hex}") == []

    write_first_run_tree(manager._chat_files_root / first_run_chat_id, FirstRunTreeStep.DONE, is_tour_asked=False)
    for chat_ref in (first_run_chat_id, f"agent-{uuid4().hex}", "", "../../etc", None):
        assert len(_offered_new_chat_ids(client, chat_ref)) == 4


def test_the_new_chat_route_offers_every_chat_but_the_first_run_chat_once_the_tour_has_finished_mid_tree(
    app: Flask, client: FlaskClient
) -> None:
    """An owner whose tour has finished is offered things to try in their other chats although the first-run chat
    was never answered; that chat's own strip stays the tree's."""
    first_run_chat_id = _first_run_chat_id(state_of(app).agent_manager)
    mark(Marker.TOUR_FINISHED)

    assert _offered_new_chat_ids(client, first_run_chat_id) == []
    for chat_ref in (f"agent-{uuid4().hex}", "", "../../etc", None):
        assert len(_offered_new_chat_ids(client, chat_ref)) == 4


def test_the_new_chat_route_offers_nothing_when_the_markers_cannot_be_read(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    block_onboarding_markers(tmp_path, monkeypatch)

    offered = _get_new_chat_suggestions(client)

    # With the markers unreadable nothing is offered, rather than everything.
    assert offered.status_code == 200
    assert offered.get_json() == {"suggestions": []}


def _wait_for_creates_to_finish(manager: AgentManager) -> None:
    wait_until_true(
        lambda: all(
            provisional.phase is not ProvisionalChatPhase.CREATING for provisional in manager.get_provisional_chats()
        ),
        10,
        "the creates to finish",
    )


def test_a_second_chat_a_person_starts_is_recorded_and_the_first_is_not(
    tmp_path: Path, signed_in_account: str
) -> None:
    """The create names the client it came from, as the New chat button's does. One chat is no second chat."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()

    first = client.post("/api/chats/create", json={"client_id": "client-1"})
    is_marked_after_the_first = is_marked(Marker.SECOND_CHAT_STARTED)
    second = client.post("/api/chats/create", json={"client_id": "client-1"})
    _wait_for_creates_to_finish(state_of(app).agent_manager)

    assert (first.status_code, second.status_code) == (201, 201)
    assert not is_marked_after_the_first
    assert is_marked(Marker.SECOND_CHAT_STARTED)


def test_a_create_no_person_asked_for_is_never_a_second_chat(tmp_path: Path, signed_in_account: str) -> None:
    """A script's create names no client, and a room is no chat with an agent: neither is a person starting a
    second chat, whatever exists already. A refused create is none either."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    _register_agent(app, f"agent-{uuid4().hex}", "Chat-1", "RUNNING")

    scripted = client.post("/api/chats/create", json={"name": "assist-1a2b3c", "message": "/assist it broke"})
    room = client.post("/api/chats/create", json={"kind": "room", "client_id": "client-1"})
    refused = client.post("/api/chats/create", json={"chat_id": "never-minted", "client_id": "client-1"})
    _wait_for_creates_to_finish(state_of(app).agent_manager)

    assert (scripted.status_code, room.status_code, refused.status_code) == (201, 201, 400)
    assert not is_marked(Marker.SECOND_CHAT_STARTED)


def test_only_another_chat_a_person_talks_to_makes_a_create_the_second(tmp_path: Path, signed_in_account: str) -> None:
    """A helper another agent started and a room are not chats a person talks to an agent in, so a first chat
    started beside them is still the first."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    manager = state_of(app).agent_manager
    with manager._lock:
        manager._agents["agent-helper"] = AgentStateItem(
            id="agent-helper", name="helper", state="RUNNING", labels={"agent_created": "true"}, work_dir="/code"
        )
        manager._agents["agent-room"] = AgentStateItem(
            id="agent-room", name="Lounge", state="RUNNING", labels={}, work_dir="/code", harness=HarnessType.ROOM
        )

    first = client.post("/api/chats/create", json={"client_id": "client-1"})
    _wait_for_creates_to_finish(manager)

    assert first.status_code == 201
    assert not manager.has_person_chat_other_than(ChatId(first.get_json()["chat_id"]))
    assert not is_marked(Marker.SECOND_CHAT_STARTED)


def test_launching_the_first_run_chat_by_its_first_message_is_no_second_chat(
    tmp_path: Path, signed_in_account: str
) -> None:
    """The chat a workspace opens on exists before its agent does, and its own launch starts no second chat."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    seeded = _first_run_chat_id(state_of(app).agent_manager)

    launched = client.post(
        "/api/chats/create", json={"chat_id": seeded, "message": START_LEARN_LABEL, "client_id": "client-1"}
    )
    _wait_for_creates_to_finish(state_of(app).agent_manager)

    assert launched.status_code == 201
    assert not is_marked(Marker.SECOND_CHAT_STARTED)


def test_a_chat_started_while_the_seeded_chat_awaits_its_first_message_is_a_second_chat(
    tmp_path: Path, signed_in_account: str
) -> None:
    """A seeded chat with no agent yet is already a chat a person talks to."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    _first_run_chat_id(state_of(app).agent_manager)

    started = client.post("/api/chats/create", json={"client_id": "client-1"})
    _wait_for_creates_to_finish(state_of(app).agent_manager)

    assert started.status_code == 201
    assert is_marked(Marker.SECOND_CHAT_STARTED)


def _intake_from_a_client(client: FlaskClient, **fields: object) -> Any:
    """An intake as the shell posts one a person typed into its launcher: naming the client and its desktop."""
    return client.post("/api/chats/intake", json={"client_id": "client-1", "desktop_id": "home", **fields})


def test_a_new_chat_a_person_starts_from_the_launcher_beside_another_is_a_second_chat(
    tmp_path: Path, signed_in_account: str
) -> None:
    """The launcher's "New Chat" goes through the intake route, which makes the chat under the create route's rule."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    manager = state_of(app).agent_manager

    first = _intake_from_a_client(client, target="new_chat", message="Teach me")
    is_marked_after_the_first = is_marked(Marker.SECOND_CHAT_STARTED)
    second = _intake_from_a_client(client, target="new_chat", message="And this, meanwhile")
    _wait_for_creates_to_finish(manager)

    assert (first.status_code, second.status_code) == (200, 200)
    assert _chat_id_of(first.get_json()["path"]) != _chat_id_of(second.get_json()["path"])
    assert not is_marked_after_the_first
    assert is_marked(Marker.SECOND_CHAT_STARTED)


def test_an_intake_that_names_no_client_starts_no_second_chat(tmp_path: Path, signed_in_account: str) -> None:
    """A script's intake makes its chat like any other, beside whatever exists, and is no person starting one."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    existing = f"agent-{uuid4().hex}"
    _register_agent(app, existing, "Chat-1", "RUNNING")

    scripted = client.post("/api/chats/intake", json={"target": "new_chat", "message": "Teach me"})
    _wait_for_creates_to_finish(state_of(app).agent_manager)

    assert scripted.status_code == 200
    made = ChatId(_chat_id_of(scripted.get_json()["path"]))
    assert made != existing
    assert state_of(app).agent_manager.has_person_chat_other_than(made)
    assert not is_marked(Marker.SECOND_CHAT_STARTED)


def test_an_intake_into_a_chat_that_exists_starts_no_second_chat(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A send and a draft into a chat the app already lists make no chat, however many chats there are."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    receiving = "agent-00000000000000000000000000000123"
    _track_claude_agent(app, receiving, "test-agent", tmp_path / "claude_config")
    _register_agent(app, f"agent-{uuid4().hex}", "Chat-2", "RUNNING")

    sent = _intake_from_a_client(
        client, target="chat", chat_id=receiving, message="Carry on", is_delivery_awaited=True
    )
    drafted = _intake_from_a_client(
        client, target="current_chat", is_draft="true", message="Draw me a seal", window_path=f"/?chat={receiving}"
    )

    assert (sent.status_code, drafted.status_code) == (200, 200)
    assert sent.get_json() == {"path": f"/?chat={receiving}"}
    assert _chat_id_of(drafted.get_json()["path"]) == receiving
    assert messenger.sent == [(receiving, "Carry on")]
    assert not is_marked(Marker.SECOND_CHAT_STARTED)


def test_a_new_chat_the_launcher_can_only_mint_is_a_second_chat_beside_another_and_not_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing signed in, or for a draft, the new chat waits for its first send; it is a chat all the same."""
    manager, client = _signed_out_app(tmp_path, monkeypatch)

    alone = _intake_from_a_client(client, target="new_chat", message="Teach me")
    is_marked_after_the_first = is_marked(Marker.SECOND_CHAT_STARTED)
    beside_it = _intake_from_a_client(client, target="new_chat", is_draft="true", message="A second thought")

    assert (alone.status_code, beside_it.status_code) == (200, 200)
    assert [provisional.phase for provisional in manager.get_provisional_chats()] == [
        ProvisionalChatPhase.AWAITING_FIRST_SEND,
        ProvisionalChatPhase.AWAITING_FIRST_SEND,
    ]
    assert not is_marked_after_the_first
    assert is_marked(Marker.SECOND_CHAT_STARTED)


def test_the_chat_about_an_app_is_a_second_chat_when_it_is_made_beside_another_and_never_when_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, client = _signed_out_app(tmp_path, monkeypatch)
    about_docs = {"target": "app_chat", "app": "docs", "app_display_name": "Docs"}

    made_alone = _intake_from_a_client(client, **about_docs)
    found = _intake_from_a_client(client, **about_docs)

    assert (made_alone.status_code, found.status_code) == (200, 200)
    assert _chat_id_of(found.get_json()["path"]) == _chat_id_of(made_alone.get_json()["path"])
    assert len(manager.get_provisional_chats()) == 1
    assert not is_marked(Marker.SECOND_CHAT_STARTED)

    made_beside_it = _intake_from_a_client(client, target="app_chat", app="files", app_display_name="Files")

    assert made_beside_it.status_code == 200
    assert len(manager.get_provisional_chats()) == 2
    assert is_marked(Marker.SECOND_CHAT_STARTED)


def test_the_lounge_an_intake_makes_is_a_room_and_no_second_chat(app: Flask, client: FlaskClient) -> None:
    _register_agent(app, f"agent-{uuid4().hex}", "Chat-1", "RUNNING")

    response = _intake_from_a_client(client, target="lounge", is_draft="true", message="@Bob ")

    assert response.status_code == 200
    assert not is_marked(Marker.SECOND_CHAT_STARTED)


def test_a_first_run_chat_awaiting_its_first_agent_answers_its_start_suggestions(tmp_path: Path) -> None:
    """The first-run chat offers its replies before any agent exists: the route answers for a seeded chat that
    is still provisional, naming the welcome's last turn as the message the set follows."""
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()
    chat_id = _first_run_chat_id(agent_manager)
    provisional = agent_manager.get_provisional_chat(chat_id)
    assert provisional is not None and provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND

    response = client.get(f"/api/chats/{chat_id}/suggestions")

    last_event = client.get(f"/api/chats/{chat_id}/events").get_json()["events"][-1]
    assert last_event["text"] == "**How do you want to start?**"
    assert response.status_code == 200
    assert response.get_json() == {
        "status": "ready",
        "after_event_id": last_event["event_id"],
        "source": "fixed",
        "suggestions": [
            {
                "suggestion_id": "start-describe",
                "label": "Describe what you want to make",
                "action": None,
                "is_recommended": True,
            },
            {
                "suggestion_id": "start-showcase",
                "label": "See what others have made",
                "action": None,
                "is_recommended": False,
            },
            {
                "suggestion_id": "start-learn",
                "label": "Learn about Studio",
                "action": None,
                "is_recommended": False,
            },
        ],
        "sets": [
            {
                "after_event_id": last_event["event_id"],
                "source": "fixed",
                "suggestions": response.get_json()["suggestions"],
            }
        ],
    }


def test_a_first_message_that_launches_the_first_run_chat_moves_its_tree(
    tmp_path: Path, signed_in_account: str
) -> None:
    """With no agent yet, the first pick rides the create; the tree moves by it as it would by a send."""
    mngr_binary, _log_path = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), mngr_binary=mngr_binary, chat_files_root=tmp_path
    )
    Path(os.environ["MNGR_AGENT_WORK_DIR"]).mkdir(parents=True, exist_ok=True)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    chat_id = _first_run_chat_id(manager)
    assert manager.get_first_run_tree_step(ChatId(chat_id)) is FirstRunTreeStep.START

    response = client.post("/api/chats/create", json={"chat_id": chat_id, "message": START_SHOWCASE_LABEL})
    wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")

    assert response.status_code == 201
    assert manager.get_first_run_tree_step(ChatId(chat_id)) is FirstRunTreeStep.DONE


def test_a_send_held_for_the_first_run_chats_agent_moves_its_tree_and_a_refused_one_does_not(
    tmp_path: Path,
) -> None:
    """The step follows what the chat took: a send kept for the agent being created counts, since it is delivered
    as that agent lands, and one the chat refused does not, since its user sends it again."""
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), chat_files_root=tmp_path)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    chat_id = ChatId(_first_run_chat_id(manager))

    # Awaiting its first send, the chat has no agent to take a message through this route.
    refused = client.post(f"/api/chats/{chat_id}/message", json={"message": START_SHOWCASE_LABEL})
    step_after_the_refusal = manager.get_first_run_tree_step(chat_id)
    with manager._lock:
        manager._provisional_chats[chat_id] = manager._provisional_chats[chat_id].model_copy_update(
            to_update(manager._provisional_chats[chat_id].field_ref().phase, ProvisionalChatPhase.CREATING)
        )
    held = client.post(f"/api/chats/{chat_id}/message", json={"message": START_SHOWCASE_LABEL})

    assert refused.status_code == 404
    assert step_after_the_refusal is FirstRunTreeStep.START
    assert held.status_code == 202
    assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.DONE


def test_a_first_run_chats_tree_moves_with_a_delivered_send_and_with_an_intakes(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the first-run chat has its agent, a message reaches the tree by whichever route delivers it: the message
    route, or an intake."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    chat_id = ChatId("agent-00000000000000000000000000000001")
    _track_claude_agent(app, chat_id, "only", tmp_path / "claude_config")
    manager: AgentManager = state_of(app).agent_manager
    mark_first_run_seed(manager.chat_files_root / chat_id)
    write_first_run_tree(manager.chat_files_root / chat_id, FirstRunTreeStep.START, is_tour_asked=False)

    sent = client.post(f"/api/chats/{chat_id}/message", json={"message": START_SHOWCASE_LABEL})
    step_after_the_send = manager.get_first_run_tree_step(chat_id)
    write_first_run_tree(manager.chat_files_root / chat_id, FirstRunTreeStep.START, is_tour_asked=False)
    intake = _intake(client, message=START_LEARN_LABEL, target="chat_selector", is_delivery_awaited=True)

    assert sent.status_code == 200
    assert step_after_the_send is FirstRunTreeStep.DONE
    assert intake.status_code == 200
    assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.DONE
    assert messenger.sent == [(chat_id, START_SHOWCASE_LABEL), (chat_id, START_LEARN_LABEL)]


_NO_SUGGESTIONS: Final[dict[str, Any]] = {
    "status": "none",
    "after_event_id": None,
    "source": None,
    "suggestions": [],
    "sets": [],
}


def test_a_chat_with_no_stored_suggestions_answers_none(tmp_path: Path) -> None:
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()
    chat_id = _seeded_chat_id(agent_manager)

    response = client.get(f"/api/chats/{chat_id}/suggestions")

    assert response.status_code == 200
    assert response.get_json() == _NO_SUGGESTIONS


def test_a_listed_chat_answers_the_suggestions_stored_in_its_folder(app: Flask, client: FlaskClient) -> None:
    _register_agent(app, "agent-suggested", "Chat-1", "RUNNING")
    none_yet = client.get("/api/chats/agent-suggested/suggestions")
    write_chat_suggestions(
        state_of(app).agent_manager.chat_files_root / "agent-suggested",
        ChatSuggestions(
            after_event_id="evt-reply-7",
            source=SuggestionSource.GENERATED,
            suggestions=(
                Suggestion(suggestion_id="s1", label="Yes, go ahead", is_recommended=True),
                Suggestion(suggestion_id="s2", label="Show me the plan first"),
            ),
        ),
    )

    response = client.get("/api/chats/agent-suggested/suggestions")

    suggestions = [
        {"suggestion_id": "s1", "label": "Yes, go ahead", "action": None, "is_recommended": True},
        {"suggestion_id": "s2", "label": "Show me the plan first", "action": None, "is_recommended": False},
    ]
    assert none_yet.get_json() == _NO_SUGGESTIONS
    assert response.status_code == 200
    assert response.get_json() == {
        "status": "ready",
        "after_event_id": "evt-reply-7",
        "source": "generated",
        "suggestions": suggestions,
        "sets": [{"after_event_id": "evt-reply-7", "source": "generated", "suggestions": suggestions}],
    }


def test_the_route_lists_every_set_stored_for_the_chat_since_the_app_started_oldest_first(
    app: Flask, client: FlaskClient
) -> None:
    """A reply that has been answered keeps its set for the pages: the stored set is the last reply's alone, and
    ``sets`` holds the earlier ones too, through the stored one's removal."""
    _register_agent(app, "agent-suggested", "Chat-1", "RUNNING")
    _register_agent(app, "agent-elsewhere", "Chat-2", "RUNNING")
    store = state_of(app).agent_manager.suggestion_store
    store.write(ChatId("agent-suggested"), make_generated_suggestions("evt-reply-1", "Yes, go ahead"))
    store.write(ChatId("agent-suggested"), make_generated_suggestions("evt-reply-2", "Show me the app"))
    store.write(ChatId("agent-elsewhere"), make_generated_suggestions("evt-reply-9", "Not now"))

    with_the_second_stored = client.get("/api/chats/agent-suggested/suggestions").get_json()
    store.remove(ChatId("agent-suggested"))
    with_none_stored = client.get("/api/chats/agent-suggested/suggestions").get_json()

    first = [{"suggestion_id": "generated-1", "label": "Yes, go ahead", "action": None, "is_recommended": False}]
    second = [{"suggestion_id": "generated-1", "label": "Show me the app", "action": None, "is_recommended": False}]
    sets = [
        {"after_event_id": "evt-reply-1", "source": "generated", "suggestions": first},
        {"after_event_id": "evt-reply-2", "source": "generated", "suggestions": second},
    ]
    assert with_the_second_stored == {
        "status": "ready",
        "after_event_id": "evt-reply-2",
        "source": "generated",
        "suggestions": second,
        "sets": sets,
    }
    assert with_none_stored == {**_NO_SUGGESTIONS, "sets": sets}


def test_a_destroyed_chats_sets_are_forgotten(tmp_path: Path) -> None:
    mngr_binary, _log_path = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(
        WebSocketBroadcaster(),
        messenger=RecordingMngrMessenger(),
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
    )
    manager.note_agent_list_known()
    seed_agent_state(manager, "agent-suggested", name="Chat-1")
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    manager.suggestion_store.write(
        ChatId("agent-suggested"), make_generated_suggestions("evt-reply-1", "Yes, go ahead")
    )
    remembered_while_listed = manager.get_remembered_suggestions(ChatId("agent-suggested"))

    destroyed = client.post("/api/chats/agent-suggested/destroy")

    assert len(remembered_while_listed) == 1
    assert destroyed.status_code == 200
    assert manager.get_remembered_suggestions(ChatId("agent-suggested")) == ()


def test_a_seeded_chat_deleted_before_its_first_send_has_its_sets_forgotten(app: Flask, client: FlaskClient) -> None:
    """A first-run chat is seeded with its start suggestions, which go from the memory with the chat."""
    agent_manager = state_of(app).agent_manager
    chat_id = _first_run_chat_id(agent_manager)
    remembered_while_listed = agent_manager.get_remembered_suggestions(ChatId(chat_id))

    deleted = client.post(f"/api/chats/{chat_id}/destroy")

    assert [suggestions.source for suggestions in remembered_while_listed] == [SuggestionSource.FIXED]
    assert deleted.status_code == 200
    assert agent_manager.get_remembered_suggestions(ChatId(chat_id)) == ()


def test_a_turns_end_works_out_suggestions_the_route_reads_pending_and_then_ready(
    app: Flask, client: FlaskClient, tmp_path: Path
) -> None:
    """The page reads ``pending`` while the model answers, hears one push when the set is stored, and then reads the
    set under the reply its own transcript ends on."""
    claude_config_dir = tmp_path / "claude_config"
    agent_state_dir = _track_claude_agent(app, "agent-123", "Chat-1", claude_config_dir)
    projects_dir = claude_config_dir / "projects" / "hash123"
    projects_dir.mkdir(parents=True)
    records = [
        {
            "type": "user",
            "uuid": "uuid-asked",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": "Build me a plant tracker"},
        },
        {
            "type": "assistant",
            "uuid": "uuid-replied",
            "timestamp": "2026-01-01T00:00:01Z",
            "message": {
                "role": "assistant",
                "model": "claude-opus-4-6",
                "content": [{"type": "text", "text": "Built. Want reminders?"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        },
    ]
    (projects_dir / "suggested-session.jsonl").write_text("".join(json.dumps(record) + "\n" for record in records))
    (agent_state_dir / "claude_session_id_history").write_text("suggested-session\n")
    state = state_of(app)
    completion = ScriptedOneShotCompletion(['<suggestion recommended="true">Yes, add reminders</suggestion>'])
    answers_while_asked: list[dict[str, Any]] = []
    completion.on_call = lambda: answers_while_asked.append(client.get("/api/chats/agent-123/suggestions").get_json())
    install_suggestion_generator(state, lambda _harness: completion, InlineExecutor())
    reply_event_id = client.get("/api/chats/agent-123/events").get_json()["events"][-1]["event_id"]
    pushes = state.broadcaster.register()
    assert state.suggestion_generator is not None

    state.suggestion_generator.consider_turn_end(ChatId("agent-123"))

    suggestions = [
        {"suggestion_id": "generated-1", "label": "Yes, add reminders", "action": None, "is_recommended": True}
    ]
    assert answers_while_asked == [
        {"status": "pending", "after_event_id": reply_event_id, "source": None, "suggestions": [], "sets": []}
    ]
    assert drain_pushes(pushes) == [{"type": "suggestions_updated", "chat_id": "agent-123"}]
    assert client.get("/api/chats/agent-123/suggestions").get_json() == {
        "status": "ready",
        "after_event_id": reply_event_id,
        "source": "generated",
        "suggestions": suggestions,
        "sets": [{"after_event_id": reply_event_id, "source": "generated", "suggestions": suggestions}],
    }
    assert completion.prompts == [
        '<turn speaker="user">\nBuild me a plant tracker\n</turn>\n'
        '<turn speaker="assistant">\nBuilt. Want reminders?\n</turn>'
    ]


def test_the_suggestions_of_a_chat_the_app_does_not_know_are_not_found(app: Flask, client: FlaskClient) -> None:
    """A folder alone is not a chat: a set left under an id the app neither lists nor holds is never answered."""
    write_chat_suggestions(
        state_of(app).agent_manager.chat_files_root / "agent-gone",
        ChatSuggestions(after_event_id="evt-1", source=SuggestionSource.FIXED, suggestions=()),
    )

    assert client.get("/api/chats/agent-gone/suggestions").status_code == 404
    assert client.get("/api/chats/agent-never/suggestions").status_code == 404


def test_a_chats_idle_compaction_defaults_to_the_workspaces_and_is_replaced_whole(
    tmp_path: Path, true_binary: str
) -> None:
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path, mngr_binary=true_binary)
    agent_manager.note_agent_list_known()
    app = create_application(build_test_state(agent_manager=agent_manager))
    client = app.test_client()
    _register_agent(app, "agent-compact", "Chat-1", "RUNNING")

    assert client.get("/api/chats/agent-compact/autocompact").get_json() == {"state": {"is_enabled": True}}

    response = client.put("/api/chats/agent-compact/autocompact", json={"is_enabled": False})

    assert response.status_code == 200
    assert response.get_json() == {"state": {"is_enabled": False}}
    assert client.get("/api/chats/agent-compact/autocompact").get_json() == {"state": {"is_enabled": False}}
    relabeled = agent_manager.get_agent_by_id("agent-compact")
    assert relabeled is not None and relabeled.labels["autocompact"] == "off"
    assert client.put("/api/chats/agent-compact/autocompact", json={"is_enabled": "sometimes"}).status_code == 400
    assert client.put("/api/chats/agent-compact/autocompact", json={}).status_code == 400
    assert client.put("/api/chats/agent-compact/autocompact", data="not json").status_code == 400
    assert client.get("/api/chats/agent-unknown/autocompact").status_code == 404
    assert client.put("/api/chats/agent-unknown/autocompact", json={"is_enabled": True}).status_code == 404


def test_a_chats_fast_mode_defaults_to_the_workspaces_and_is_replaced_whole(tmp_path: Path) -> None:
    """A chat with no mode of its own reads as a new chat would start; a write is the chat's from then on."""
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    app = create_application(build_test_state(agent_manager=agent_manager))
    client = app.test_client()
    _register_agent(app, "agent-fast", "Chat-1", "RUNNING")

    assert client.get("/api/chats/agent-fast/fast-mode").get_json() == {"state": {"mode": "off", "is_switched": False}}

    response = client.put("/api/chats/agent-fast/fast-mode", json={"mode": "auto", "is_switched": True})

    assert response.status_code == 200
    assert client.get("/api/chats/agent-fast/fast-mode").get_json() == {"state": {"mode": "auto", "is_switched": True}}
    assert client.put("/api/chats/agent-fast/fast-mode", json={"mode": "faster"}).status_code == 400
    assert client.get("/api/chats/agent-unknown/fast-mode").status_code == 404
    assert client.put("/api/chats/agent-unknown/fast-mode", json={"mode": "on"}).status_code == 404


def test_create_chat_relaunches_a_failed_chat_under_its_id(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's "Try again" launches a chat whose create failed by naming its id: the record
    keeps its id and name and goes back to the creating phase."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1")
    pushes = agent_manager.broadcaster.register()

    response = client.post("/api/chats/create", json={"chat_id": failed.chat_id})

    assert response.status_code == 201
    body = response.get_json()
    assert body["chat_id"] == failed.chat_id
    assert body["display_name"] == failed.name
    # The relaunch is pushed to every page before the creation thread can settle it, so the
    # push is what says the record went back to the creating phase.
    pushed = []
    while not pushes.empty():
        message = pushes.get_nowait()
        assert message is not None, "the broadcaster evicted the test's client"
        pushed.append(json.loads(message))
    assert any(
        push["type"] == "provisional_chat_created"
        and push["chat_id"] == failed.chat_id
        and push["phase"] == ProvisionalChatPhase.CREATING.value
        for push in pushed
    )


def test_create_chat_with_should_wait_answers_the_creates_own_failure(
    config: Config,
    signed_in_account: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    false_binary: str,
) -> None:
    """``should_wait`` holds the answer until ``mngr create`` has finished, so a caller outside
    the workspace (``message_chat.py --create``) gets the create's own verdict rather than a
    201 for a chat that then fails behind its back."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    state = build_test_state(
        config=config,
        agent_manager=AgentManager.build(
            WebSocketBroadcaster(), mngr_binary=false_binary, chat_files_root=tmp_path / "chats"
        ),
    )
    state.agent_manager.note_agent_list_known()
    app = create_application(state)
    # The primary's work dir has to exist for ``false`` to run there and fail as ``mngr create`` would.
    state.agent_manager._agents["agent-123"] = AgentStateItem(
        id="agent-123", name="primary", state="RUNNING", labels={}, work_dir=str(tmp_path)
    )

    response = app.test_client().post(
        "/api/chats/create",
        json={
            "name": "assist-1a2b3c",
            "message": "/assist it broke",
            "labels": {"auto_open": "true"},
            "should_wait": True,
        },
    )

    assert response.status_code == 500
    assert response.get_json()["detail"].startswith("mngr create exited with code 1")
    [record] = state.agent_manager.get_provisional_chats()
    assert record.phase is ProvisionalChatPhase.FAILED and record.name == "assist-1a2b3c"


def test_create_chat_refuses_a_label_the_app_sets_itself_with_a_400(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")

    response = client.post("/api/chats/create", json={"labels": {"account": "someone-else"}})

    assert response.status_code == 400
    assert "account" in response.get_json()["detail"]


def test_the_messaging_scripts_create_is_the_one_this_route_takes(app: Flask) -> None:
    """``system/scripts/message_chat.py --create`` is standard-library only and cannot import this
    package, so its copy of the route's path and the fields it posts are
    pinned here. ``CreateChatRequest`` forbids unknown fields, and the script reads that refusal as
    a chat app from before them: a rename on this side would send every Imbue Studio chat back to the
    bare ``mngr create`` without a single failing test."""
    assert message_chat.CREATE_CHAT_PATH in {rule.rule for rule in app.url_map.iter_rules()}
    body = message_chat.create_request_body(
        message_chat.CreateRequest(
            name="assist-1a2b3c",
            message="/assist it broke",
            labels={"auto_open": "true"},
        )
    )

    parsed = CreateChatRequest.model_validate(body)
    assert parsed.name == "assist-1a2b3c"
    assert parsed.message == "/assist it broke"
    assert parsed.labels == {"auto_open": "true"}
    assert body[message_chat.WAIT_FIELD] is True and parsed.should_wait is True


def test_create_chat_refuses_an_id_it_never_minted(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")

    response = client.post("/api/chats/create", json={"chat_id": "never-minted"})

    assert response.status_code == 400
    assert "never-minted" in response.get_json()["detail"]


def test_create_chat_with_nothing_signed_in_is_refused_as_needing_a_provider(
    client: FlaskClient, app: Flask, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create with no account left to run on says so in words, with the kind the chat root opens the provider
    gate on."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    delete_account(signed_in_account)

    response = client.post("/api/chats/create", json={})

    assert response.status_code == 400
    assert response.get_json() == {
        "detail": "Connect an AI provider to start chatting.",
        "user_facing_message": "Connect an AI provider to start chatting.",
        "routine": True,
        "kind": "no_provider_account",
    }


def test_create_chat_naming_a_signed_out_account_is_refused_in_words(
    client: FlaskClient, app: Flask, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create naming an account deleted since the page read the list is refused with the signed-out kind and a
    sentence, not the account store's "no such account: <id>"."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    removed, _ = mint_account_dir()
    commit_account(removed, "anthropic", "Anthropic")
    delete_account(removed)

    response = client.post("/api/chats/create", json={"account_id": removed})

    assert response.status_code == 400
    sentence = "The account this chat was going to start on was signed out. Choose a provider to start it on."
    assert response.get_json() == {
        "detail": sentence,
        "user_facing_message": sentence,
        "routine": True,
        "kind": "account_signed_out",
    }


def test_create_chat_naming_no_account_skips_a_removed_most_recent_one(
    client: FlaskClient, app: Flask, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rail's New chat names no account: once the most recently used account is removed, the create starts on
    the account still signed in rather than the removed one."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    removed, _ = mint_account_dir()
    commit_account(removed, "anthropic", "Anthropic")
    delete_account(removed)

    response = client.post("/api/chats/create", json={})

    assert response.status_code == 201
    provisional = state_of(app).agent_manager.get_provisional_chat(response.get_json()["chat_id"])
    assert provisional is not None
    assert provisional.account_id == signed_in_account


def test_create_chat_rejects_a_conflicting_explicit_name_with_a_409(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicitly requested name that collides answers 409, so the caller can
    retry with another name instead of watching the background create fail."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager
    with agent_manager._lock:
        agent_manager._agents["agent-1"] = AgentStateItem(
            id="agent-1", name="Chat-2", state="RUNNING", labels={"display_name": "Chat 2"}, work_dir=None
        )

    response = client.post("/api/chats/create", json={"name": "chat 2"})

    assert response.status_code == 409
    assert "chat 2" in response.get_json()["detail"]


def test_get_events_seeds_pending_tool_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hitting /api/chats/{id}/events for a Claude session with an unmatched tool_use
    seeds the AgentManager's transcript-derived signals so the activity indicator
    reads ``TOOL_RUNNING`` immediately.
    """
    agent_id = "agent-pending-tool"
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", agent_id)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))

    state_dir = tmp_path / "agents" / agent_id
    state_dir.mkdir(parents=True)

    claude_config_dir = tmp_path / "claude_config"
    (state_dir / "env").write_text(f"CLAUDE_CONFIG_DIR={claude_config_dir}\n")
    projects_dir = claude_config_dir / "projects" / "hash123"
    projects_dir.mkdir(parents=True)
    session_id = "test-session-id"
    session_file = projects_dir / f"{session_id}.jsonl"
    # An assistant message that includes a tool_use, with no matching tool_result.
    session_file.write_text(
        json.dumps(
            {
                "type": "assistant",
                "uuid": "uuid-1",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {
                    "role": "assistant",
                    "model": "claude-opus-4-6",
                    "content": [
                        {"type": "text", "text": "running a command"},
                        {"type": "tool_use", "id": "call_a", "name": "Bash", "input": {"command": "ls"}},
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            }
        )
        + "\n"
    )
    (state_dir / "claude_session_id_history").write_text(f"{session_id}\n")

    broadcaster = WebSocketBroadcaster()
    manager = AgentManager.build(broadcaster)
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id,
            name="seed-agent",
            state="RUNNING",
            labels={},
            work_dir=str(tmp_path / "work"),
        )
    manager._ensure_activity_tracking(agent_id)

    app = create_application(build_test_state(agent_manager=manager))

    try:
        test_client = app.test_client()
        response = test_client.get(f"/api/chats/{agent_id}/events")
        assert response.status_code == 200

        # The watcher creation path seeds transcript-derived state
        # synchronously. Assert before ``stop()``, which clears these
        # caches alongside the marker watchers.
        with manager._lock:
            tracker = manager._activity_tracker_by_agent[agent_id]
            assert (
                tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
                == ActivityState.TOOL_RUNNING
            )
            assert manager._activity_state_by_agent[agent_id] == ActivityState.TOOL_RUNNING
    finally:
        manager.stop()


def test_stream_filtered_events_forwards_only_matching_events() -> None:
    """The shared stream loop yields only events that pass its predicate.

    The main stream forwards main-session events and drops subagent-session
    events, which share the same per-agent queue. A queued ``None`` ends the
    stream, keeping the test deterministic.
    """
    event_queues = AgentEventQueues()
    event_queue = event_queues.register("agent-1")

    # Subagent event first so a missing filter would forward it before the main one.
    event_queue.put({"event_id": "sub-evt", "session_id": "agent-sub"})
    event_queue.put({"event_id": "main-evt", "session_id": "main-1"})
    # Plugin/app events have no session_id and must still pass through.
    event_queue.put({"event_id": "no-session"})
    event_queue.put(None)

    def is_main_session_event(event: dict[str, object]) -> bool:
        session_id = event.get("session_id")
        return session_id is None or session_id == "main-1"

    frames = list(_stream_filtered_events("agent-1", event_queues, event_queue, is_main_session_event))
    forwarded_ids = [json.loads(frame[len("data: ") :])["event_id"] for frame in frames if frame.startswith("data: ")]

    assert forwarded_ids == ["main-evt", "no-session"]
    assert "sub-evt" not in forwarded_ids


def test_destroy_rejects_is_primary_agent(client: FlaskClient, app: Flask) -> None:
    """POST /api/chats/<id>/destroy returns 400 for the services agent.

    The chat list the app pushes omits agents carrying ``is_primary=true``; this
    server-side guard prevents direct callers (curl, scripted use, etc.)
    from accidentally tearing down the workspace.
    """
    agent_manager: AgentManager = state_of(app).agent_manager
    services_agent = AgentStateItem(
        id="services-1",
        name="system-services",
        state="RUNNING",
        labels={"is_primary": "true", "workspace": "my-ws"},
        work_dir="/home/user/workspace",
    )
    agent_manager._agents[services_agent.id] = services_agent

    response = client.post(f"/api/chats/{services_agent.id}/destroy")
    assert response.status_code == 400
    assert "is_primary" in response.get_json()["detail"]
    # The guard runs *before* the destroy subprocess, so the agent is still
    # present in the agent manager's state.
    assert services_agent.id in agent_manager._agents


def _register_agent(app: Flask, agent_id: str, name: str, state: str) -> None:
    """Insert an agent into the AgentManager's state for endpoint tests."""
    agent_manager: AgentManager = state_of(app).agent_manager
    agent_manager._agents[agent_id] = AgentStateItem(
        id=agent_id,
        name=name,
        state=state,
        labels={},
        work_dir="/code",
    )


def _track_claude_agent(app: Flask, agent_id: str, name: str, claude_config_dir: Path) -> Path:
    """Register a claude agent whose state dir (under the test's isolated host dir) names ``claude_config_dir``.

    The read routes resolve an agent through the manager, which derives the state dir from
    the host dir and the config dir from the state dir's env file, so a test that wants the
    routes to read its fixture transcript registers the agent this way. Returns the state dir.
    """
    state_dir = Path(os.environ["MNGR_HOST_DIR"]) / "agents" / agent_id
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "env").write_text(f"CLAUDE_CONFIG_DIR={claude_config_dir}\n")
    # A running claude has finished starting: its SessionStart hook wrote this.
    (state_dir / "session_started").touch()
    _register_agent(app, agent_id, name, "RUNNING")
    return state_dir


def test_start_unknown_agent_returns_404(client: FlaskClient) -> None:
    """POST /api/chats/<id>/start returns 404 for an unknown agent."""
    response = client.post("/api/chats/nonexistent/start")
    assert response.status_code == 404


def test_start_invokes_in_process_start_with_agent_name(client: FlaskClient, app: Flask) -> None:
    """The endpoint delegates to the in-process additive ``start_agent`` keyed by name.

    It calls ``start_agent(<name>)`` in this process, so mngr's config, env and cwd apply as
    they do to every other in-process mngr call here, rather than shelling out to ``mngr start``.
    """
    _register_agent(app, "agent-running", "running-agent", "RUNNING")

    with patch("imbue.chat.server.start_agent") as mock_start:
        response = client.post("/api/chats/agent-running/start")

    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"
    mock_start.assert_called_once_with("running-agent")


def test_start_failure_returns_500(client: FlaskClient, app: Flask) -> None:
    """A failed start surfaces as a 500 carrying the mngr error message."""
    _register_agent(app, "agent-stopped", "stopped-agent", "STOPPED")

    with patch(
        "imbue.chat.server.start_agent",
        side_effect=AgentStartError("stopped-agent", "boom"),
    ):
        response = client.post("/api/chats/agent-stopped/start")

    assert response.status_code == 500
    assert "boom" in response.get_json()["detail"]


def test_destroy_argv_accepted_by_live_cli() -> None:
    """Confront the ``mngr destroy`` argv with the live ``imbue.mngr.main.cli``
    tree, so a rename of that subcommand/flag in a new mngr fails here at merge
    time rather than only surfacing at runtime."""
    assert_mngr_argv_valid(_build_chat_destroy_command("mngr", ("agent-demo1", "agent-demo2")))


def test_stop_argv_accepted_by_live_cli() -> None:
    """The ``mngr stop`` argv, confronted with the live CLI tree exactly as the
    destroy argv is."""
    assert_mngr_argv_valid(_build_chat_stop_command("mngr", "demo"))


def test_stop_unknown_agent_returns_404(client: FlaskClient) -> None:
    """POST /api/chats/<id>/stop returns 404 for an unknown agent."""
    response = client.post("/api/chats/nonexistent/stop")
    assert response.status_code == 404


def test_stop_rejects_is_primary_agent(client: FlaskClient, app: Flask) -> None:
    """POST /api/chats/<id>/stop returns 400 for the services agent.

    Stopping the services agent would take down every supervised service in
    the workspace, so the endpoint refuses it exactly as destroy does -- and
    the guard runs before any subprocess, so the agent's tracked state is
    untouched.
    """
    agent_manager: AgentManager = state_of(app).agent_manager
    services_agent = AgentStateItem(
        id="services-stop-1",
        name="system-services",
        state="RUNNING",
        labels={"is_primary": "true", "workspace": "my-ws"},
        work_dir="/home/user/workspace",
    )
    agent_manager._agents[services_agent.id] = services_agent

    response = client.post(f"/api/chats/{services_agent.id}/stop")
    assert response.status_code == 400
    assert "is_primary" in response.get_json()["detail"]
    assert services_agent.id in agent_manager._agents


def test_serves_the_built_bundle_from_its_static_assets(tmp_path: Path) -> None:
    """The chat document links its hashed assets under ``/assets/``; the app serves them itself."""
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "assets" / "chat-abc123.js").write_text("console.log('chat');")
    # The document beside assets/: what a traversal out of assets/ would reach if the route let it.
    (static / "chat.html").write_text("<!doctype html><html></html>")
    state = build_test_state()
    state.static_directory = static
    client = create_application(state).test_client()

    served = client.get("/assets/chat-abc123.js")
    assert served.status_code == 200
    assert served.data == b"console.log('chat');"
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/assets/../chat.html").status_code == 404


def test_caches_an_asset_named_from_its_content_for_good_and_revalidates_the_rest(tmp_path: Path) -> None:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "assets" / "chat-D4x_9-Qa.js").write_text("console.log('chat');")
    (static / "assets" / "chat.js").write_text("console.log('chat');")
    state = build_test_state()
    state.static_directory = static
    client = create_application(state).test_client()

    hashed = client.get("/assets/chat-D4x_9-Qa.js")
    unhashed = client.get("/assets/chat.js")

    assert hashed.cache_control.max_age == 365 * 24 * 60 * 60
    assert hashed.cache_control.immutable
    assert unhashed.cache_control.no_cache
    assert not unhashed.cache_control.immutable


def test_serves_image_at_its_absolute_path(client: FlaskClient, tmp_path: Path) -> None:
    """A request for an existing image file's absolute path streams its bytes inline."""
    image_path = tmp_path / "chart.png"
    image_bytes = b"fake-png-bytes"
    image_path.write_bytes(image_bytes)

    response = client.get(str(image_path))

    assert response.status_code == 200
    assert response.content_type == "image/png"
    assert response.data == image_bytes
    # Inline (rendered), not a forced download.
    assert "attachment" not in response.headers.get("Content-Disposition", "")
    # Cached aggressively: filenames are unique per image by convention.
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_ignores_requested_at_cache_busting_query(client: FlaskClient, tmp_path: Path) -> None:
    """The frontend's per-message ``?requested_at=`` cache key is ignored server-side.

    The query string never reaches ``try_serve_file`` (Flask splits it off before
    routing), so a request carrying it serves the same file with the same headers
    as the bare path. It exists only to make the browser treat each message's URL
    as distinct so a new message never renders a stale cached copy.
    """
    image_path = tmp_path / "chart.png"
    image_path.write_bytes(b"fake-png-bytes")

    tagged = client.get(f"{image_path}?requested_at=2026-07-24T00%3A00%3A00Z")

    assert tagged.status_code == 200
    assert tagged.content_type == "image/png"
    assert tagged.data == b"fake-png-bytes"
    assert tagged.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_serves_image_as_an_attachment_for_the_lightbox_download(client: FlaskClient, tmp_path: Path) -> None:
    """The lightbox's Download asks for the image with ``download``, beside its message's cache key: the image comes
    as an attachment under its own name, and a missing one is a not-found in plain words the lightbox can show."""
    image_path = tmp_path / "chart.png"
    image_path.write_bytes(b"fake-png-bytes")

    downloaded = client.get(f"{image_path}?requested_at=2026-07-24T00%3A00%3A00Z&download=")

    assert downloaded.status_code == 200
    assert downloaded.content_type == "image/png"
    assert downloaded.data == b"fake-png-bytes"
    assert downloaded.headers["Content-Disposition"] == "attachment; filename=chart.png"

    missing = client.get(f"{tmp_path / 'gone.png'}?download=")
    assert missing.status_code == 404
    assert missing.content_type.startswith("text/plain")
    assert missing.get_data(as_text=True) == f"There's nothing at {tmp_path / 'gone.png'}."
    assert "Content-Disposition" not in missing.headers


def test_serves_image_in_nested_subdirectory(client: FlaskClient, tmp_path: Path) -> None:
    """Nested paths under the write directory are served (agents may organize per run)."""
    nested_dir = tmp_path / "images" / "run-3"
    nested_dir.mkdir(parents=True)
    image_path = nested_dir / "diagram.webp"
    image_path.write_bytes(b"fake-webp-bytes")

    response = client.get(str(image_path))

    assert response.status_code == 200
    assert response.content_type == "image/webp"


def test_serves_image_with_uppercase_extension(client: FlaskClient, tmp_path: Path) -> None:
    """Image extensions are matched case-insensitively."""
    image_path = tmp_path / "SHOT.PNG"
    image_path.write_bytes(b"fake-png-bytes")

    response = client.get(str(image_path))

    assert response.status_code == 200
    assert response.content_type == "image/png"


def test_serves_svg_with_hardened_headers(client: FlaskClient, tmp_path: Path) -> None:
    """SVG is served as an image but locked down for direct navigation."""
    image_path = tmp_path / "plot.svg"
    image_path.write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")

    response = client.get(str(image_path))

    assert response.status_code == 200
    # Werkzeug appends "; charset=utf-8" to the XML-based svg type; harmless.
    assert response.content_type.startswith("image/svg+xml")
    assert response.headers["Content-Security-Policy"] == "default-src 'none'; style-src 'unsafe-inline'"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_missing_image_path_returns_404_not_app_shell(client: FlaskClient, tmp_path: Path) -> None:
    """A typo'd image path renders a broken image (404), never the SPA shell."""
    missing_path = tmp_path / "nope.png"

    response = client.get(str(missing_path))

    assert response.status_code == 404


def test_directory_with_image_extension_returns_404(client: FlaskClient, tmp_path: Path) -> None:
    """A directory whose name ends in an image extension is not a servable file."""
    directory = tmp_path / "weird.png"
    directory.mkdir()

    response = client.get(str(directory))

    assert response.status_code == 404


def test_nonexistent_path_is_not_a_chat_page(client: FlaskClient, tmp_path: Path) -> None:
    """A path matching no file is not a chat page either: the chat app has no client-side routes to fall through to.
    A browser at such an address gets a page with a way back rather than a data body."""
    response = client.get(str(tmp_path / "some" / "client" / "route"))

    assert response.status_code == 404
    assert response.mimetype == "text/html"
    page = response.get_data(as_text=True)
    assert "This page isn't part of chat." in page
    assert 'location.assign("/")' in page


def test_an_old_chat_address_gets_a_page_not_a_missing_chat(client: FlaskClient) -> None:
    for old_address in ("/new", "/send"):
        response = client.get(old_address)

        assert response.status_code == 404
        assert "This page isn't part of chat." in response.get_data(as_text=True)


def test_an_unknown_api_path_still_answers_with_data(client: FlaskClient) -> None:
    response = client.get("/api/not-a-route/at-all")

    assert response.status_code == 404
    assert response.get_json()["detail"] == "Nothing is served at '/api/not-a-route/at-all'"


def test_serves_image_with_spaces_in_filename(client: FlaskClient, tmp_path: Path) -> None:
    """A descriptive filename with spaces (percent-encoded in the URL) still serves.

    The whole feature relies on the framework percent-decoding the catch-all path
    before the handler reconstructs the on-disk path; pin that for a filename an
    agent told to use 'descriptive' names could realistically produce.
    """
    image_path = tmp_path / "my chart 2026.png"
    image_bytes = b"fake-png-bytes"
    image_path.write_bytes(image_bytes)

    response = client.get(quote(str(image_path)))

    assert response.status_code == 200
    assert response.content_type == "image/png"
    assert response.data == image_bytes


def test_serves_image_with_unicode_filename(client: FlaskClient, tmp_path: Path) -> None:
    """A non-ASCII filename (percent-encoded in the URL) serves the right bytes."""
    image_path = tmp_path / "gráfico.png"
    image_bytes = b"fake-png-bytes"
    image_path.write_bytes(image_bytes)

    response = client.get(quote(str(image_path)))

    assert response.status_code == 200
    assert response.data == image_bytes


def test_serves_non_image_file_as_download(client: FlaskClient, tmp_path: Path) -> None:
    """A non-image file is served as an attachment (download), not rendered inline."""
    file_path = tmp_path / "q4-report.pdf"
    file_bytes = b"%PDF-1.4 fake-pdf-bytes"
    file_path.write_bytes(file_bytes)

    response = client.get(str(file_path))

    assert response.status_code == 200
    assert response.data == file_bytes
    disposition = response.headers.get("Content-Disposition", "")
    assert "attachment" in disposition
    assert "q4-report.pdf" in disposition
    # Downloaded, not sniffed into an inline-executable type.
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    # Cached forever like inline images.
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_serves_extensionless_file_as_download(client: FlaskClient, tmp_path: Path) -> None:
    """A file with no extension is still served as a download when it exists."""
    file_path = tmp_path / "server-log"
    file_bytes = b"line one\nline two\n"
    file_path.write_bytes(file_bytes)

    response = client.get(str(file_path))

    assert response.status_code == 200
    assert response.data == file_bytes
    assert "attachment" in response.headers.get("Content-Disposition", "")


def test_missing_non_image_path_is_not_a_download(client: FlaskClient, tmp_path: Path) -> None:
    """A non-image path with no file behind it is a plain not-found, never a download."""
    response = client.get(str(tmp_path / "does-not-exist.pdf"))

    assert response.status_code == 404
    assert "attachment" not in response.headers.get("Content-Disposition", "")


def test_create_chat_carries_the_project_id_beside_the_request_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``project_id`` is accepted on ``POST /api/chats/create`` and is not mistaken for a chat field.

    Chat membership rides the agent's ``project`` label rather than the member
    list, so the project a chat is created in travels with the create request.
    The request model forbids unknown fields, so this guards the split.
    """
    monkeypatch.delenv("MNGR_AGENT_WORK_DIR", raising=False)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    test_client = create_application(build_test_state()).test_client()

    response = test_client.post("/api/chats/create", json={"name": "test-chat", "project_id": "alpha"})

    # Still the no-work-dir failure, i.e. the extra field reached the label path
    # rather than being rejected as an unknown request field.
    assert response.status_code == 400
    assert "project_id" not in response.get_json()["detail"]


@pytest.mark.timeout(15)
def test_websocket_snapshot_exposes_each_agent_project_label(app: Flask) -> None:
    """The agent payload the frontend already receives carries the project label.

    That label is where a chat starts out filed; an agent without one is in no
    project at all, which is ordinary -- Everything enumerates the machine, so
    it still shows up there.
    """
    agent_manager = state_of(app).agent_manager
    with agent_manager._lock:
        agent_manager._agents["chat-1"] = AgentStateItem(
            id="chat-1",
            name="filed-chat",
            state="RUNNING",
            labels={"user_created": "true", "project": "alpha"},
            work_dir=None,
        )
        agent_manager._agents["chat-2"] = AgentStateItem(
            id="chat-2",
            name="loose-chat",
            state="RUNNING",
            labels={"user_created": "true"},
            work_dir=None,
        )

    with serve_app(app) as served:
        ws = open_ws(served, "/api/ws")
        try:
            agents_message = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
        finally:
            close_ws(ws)

    assert agents_message["type"] == "chats_updated"
    project_by_chat_id = {chat["chat_id"]: chat["project"] for chat in agents_message["chats"]}
    assert project_by_chat_id == {"chat-1": "alpha", "chat-2": None}


@pytest.mark.timeout(15)
def test_websocket_replays_the_provisional_chats_before_the_agent_list(
    app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent list ends the connect-time replay: a page drops the records the replay did not
    carry when the list arrives, so the records have to come first."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    failed = seed_failed_chat(state_of(app).agent_manager, ChatId("failed-1"), "Chat 1")

    with serve_app(app) as served:
        ws = open_ws(served, "/api/ws")
        try:
            first = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
            second = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
        finally:
            close_ws(ws)

    assert first["type"] == "provisional_chat_created"
    assert first["chat_id"] == failed.chat_id
    assert first["phase"] == ProvisionalChatPhase.FAILED.value
    assert second["type"] == "chats_updated"


@pytest.mark.timeout(15)
def test_a_page_that_connects_after_a_chat_was_discarded_hears_the_discard_with_the_messages_it_held(
    app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page whose socket was down when a chat being created was deleted still learns which of its messages the chat
    app dropped, so it can put them back in the box."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")
    agent_manager = state_of(app).agent_manager
    with agent_manager._lock:
        agent_manager._provisional_chats[ChatId("proto-1")] = ProvisionalChat(
            chat_id=ChatId("proto-1"), name="Chat 9", account_id="acct-1", phase=ProvisionalChatPhase.CREATING
        )
    agent_manager.hold_send_for_chat_being_created(ChatId("proto-1"), "m-1", "hello", HeldSendOrigin.CLIENT)
    assert agent_manager.discard_provisional_chat("proto-1") is True

    with serve_app(app) as served:
        ws = open_ws(served, "/api/ws")
        try:
            first = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
            second = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
        finally:
            close_ws(ws)

    assert first["type"] == "provisional_chat_completed"
    assert first["chat_id"] == "proto-1"
    assert (first["success"], first["error"]) == (False, None)
    assert [(held["message_id"], held["text"]) for held in first["held_sends"]] == [("m-1", "hello")]
    assert second["type"] == "chats_updated"


class _DiscardingAfterReplayReadAgentManager(AgentManager):
    """Discards a chat once, right after a connect-time replay has read the provisional chats."""

    discard_after_read: str | None = None

    def get_provisional_chats(self) -> list[ProvisionalChat]:
        provisional_chats = super().get_provisional_chats()
        chat_id, self.discard_after_read = self.discard_after_read, None
        if chat_id is not None:
            self.discard_provisional_chat(chat_id)
        return provisional_chats


@pytest.mark.timeout(15)
def test_a_chat_discarded_while_a_page_connects_is_replayed_as_its_record_then_its_discard(
    config: Config, tmp_path: Path, messenger: RecordingMngrMessenger
) -> None:
    """A chat deleted between the replay's read of the provisional chats and its read of the discards is in both, and
    its discard comes after its record, so the page drops the record again before the chat list ends the replay."""
    manager = _DiscardingAfterReplayReadAgentManager.build(
        WebSocketBroadcaster(), messenger=messenger, chat_files_root=tmp_path / "chats"
    )
    manager.note_agent_list_known()
    app = create_application(build_test_state(config=config, agent_manager=manager))
    with manager._lock:
        manager._provisional_chats[ChatId("proto-1")] = ProvisionalChat(
            chat_id=ChatId("proto-1"), name="Chat 9", account_id="acct-1", phase=ProvisionalChatPhase.CREATING
        )
    manager.hold_send_for_chat_being_created(ChatId("proto-1"), "m-1", "hello", HeldSendOrigin.CLIENT)
    manager.discard_after_read = "proto-1"

    with serve_app(app) as served:
        ws = open_ws(served, "/api/ws")
        try:
            replayed = [json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT)) for _ in range(3)]
        finally:
            close_ws(ws)

    assert [(message["type"], message.get("chat_id")) for message in replayed] == [
        ("provisional_chat_created", "proto-1"),
        ("provisional_chat_completed", "proto-1"),
        ("chats_updated", None),
    ]
    assert [(held["message_id"], held["text"]) for held in replayed[1]["held_sends"]] == [("m-1", "hello")]


@pytest.mark.timeout(15)
def test_the_chat_list_a_page_connects_to_says_where_the_first_conversation_stands_and_whether_it_asked_for_the_tour(
    app: Flask, client: FlaskClient
) -> None:
    """The chat root tells the shell from this, so a page that connects mid-tree, or after an older build ended the
    tree asking for the tour, learns it without a push."""
    chat_id = _first_run_chat_id(state_of(app).agent_manager)

    def replayed_chat_list() -> dict[str, Any]:
        with serve_app(app) as served:
            ws = open_ws(served, "/api/ws")
            try:
                message = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
                while message["type"] != "chats_updated":
                    message = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
            finally:
                close_ws(ws)
        return message

    def pending_and_tour_asked(chat_list: dict[str, Any]) -> tuple[bool, bool]:
        return chat_list["is_first_conversation_pending"], chat_list["is_tour_asked_by_first_conversation"]

    replayed_at_the_start = replayed_chat_list()
    write_first_run_tree(
        state_of(app).agent_manager.chat_files_root / chat_id, FirstRunTreeStep.DONE, is_tour_asked=True
    )

    assert pending_and_tour_asked(replayed_at_the_start) == (True, False)
    assert pending_and_tour_asked(replayed_chat_list()) == (False, True)


@pytest.mark.timeout(15)
def test_a_page_that_connects_before_the_first_agent_listing_gets_its_chat_list_from_that_listing(
    config: Config, signed_in_account: str, tmp_path: Path, messenger: RecordingMngrMessenger
) -> None:
    """The app serves while it first reads the agent list. A page connected by then is replayed what the app
    holds but no chat list -- an empty one would read as every chat gone -- and gets the list the read pushes."""
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger, chat_files_root=tmp_path / "chats")
    app = create_application(build_test_state(config=config, agent_manager=manager))
    failed = seed_failed_chat(manager, ChatId("failed-1"), "Chat 1")

    with serve_app(app) as served:
        ws = open_ws(served, "/api/ws")
        try:
            replayed = json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))
            assert ws.receive(timeout=0.5) is None
            manager._adopt_initial_listing(
                [
                    AgentInfo(
                        id="listed-chat",
                        name="listed-chat",
                        state="RUNNING",
                        agent_state_dir=tmp_path / "listed-chat",
                        claude_config_dir=tmp_path / "claude_config",
                        labels={"user_created": "true"},
                    )
                ]
            )
            pushed = [json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT))]
            while pushed[-1]["type"] != "chats_updated":
                pushed.append(json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT)))
        finally:
            close_ws(ws)

    assert replayed["type"] == "provisional_chat_created"
    assert replayed["chat_id"] == failed.chat_id
    assert "listed-chat" in {chat["chat_id"] for chat in pushed[-1]["chats"]}


def _write_claude_session(claude_config_dir: Path, session_id: str, events: list[dict[str, Any]]) -> None:
    projects_dir = claude_config_dir / "projects" / "hash123"
    projects_dir.mkdir(parents=True, exist_ok=True)
    (projects_dir / f"{session_id}.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))


def _user_event(uuid: str, timestamp: str, content: str) -> dict[str, Any]:
    return {"type": "user", "uuid": uuid, "timestamp": timestamp, "message": {"role": "user", "content": content}}


def _two_member_chat(app: Flask, tmp_path: Path) -> tuple[str, str]:
    """A chat that moved from a stopped, archived claude agent (two events, one a tool result with a
    payload) to a running one (two user turns); returns the two agent ids."""
    first, second = "agent-first-member", "agent-second-member"
    first_state_dir = _track_claude_agent(app, first, f"archived-1-Chat-1-{first}", tmp_path / "first_config")
    _write_claude_session(
        tmp_path / "first_config",
        "first-session",
        [
            _user_event("f-1", "2026-01-01T00:00:00Z", "Hello from the first agent"),
            {
                "type": "user",
                "uuid": "f-2",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "toolu_f", "content": "z" * 900}],
                },
            },
        ],
    )
    (first_state_dir / "claude_session_id_history").write_text("first-session\n")
    second_state_dir = _track_claude_agent(app, second, "Chat-1", tmp_path / "second_config")
    _write_claude_session(
        tmp_path / "second_config",
        "second-session",
        [
            _user_event("s-1", "2026-01-02T00:00:00Z", "Hello from the second agent"),
            _user_event("s-2", "2026-01-02T00:00:01Z", "And again"),
        ],
    )
    (second_state_dir / "claude_session_id_history").write_text("second-session\n")
    manager: AgentManager = state_of(app).agent_manager
    with manager._lock:
        manager._agents[first] = manager._agents[first].model_copy_update(
            to_update(manager._agents[first].field_ref().state, "STOPPED")
        )
    manager._chat_record_store.write(make_two_member_chat_record(first, second, first_event_count=2))
    manager.refresh_chat_records()
    return first, second


def test_a_two_member_chat_reads_as_one_transcript_with_the_switch_between(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    first, second = _two_member_chat(app, tmp_path)
    switch_id = agent_switch_event_id(ChatId(first), 1)

    whole = client.get(f"/api/chats/{first}/events").get_json()
    assert (whole["offset"], whole["total"]) == (0, 5)
    assert [event["type"] for event in whole["events"]] == [
        "user_message",
        "tool_result",
        "agent_switch",
        "user_message",
        "user_message",
    ]
    assert [event["agent_id"] for event in whole["events"]] == [first, first, second, second, second]
    switch = whole["events"][2]
    assert switch["event_id"] == switch_id
    assert (switch["from_agent_id"], switch["to_agent_id"], switch["seq"]) == (first, second, 1)
    first_ids = [event["event_id"] for event in whole["events"][:2]]
    second_ids = [event["event_id"] for event in whole["events"][3:]]

    # Paging older from the live segment's first event crosses the chip into the archived one.
    before = client.get(f"/api/chats/{first}/events?before={second_ids[0]}&limit=2").get_json()
    assert ([event["event_id"] for event in before["events"]], before["offset"]) == ([first_ids[1], switch_id], 1)
    # A jump lands inside the live segment by chat-global offset; paging newer from the chip too.
    jump = client.get(f"/api/chats/{first}/events?offset=3&limit=1").get_json()
    assert ([event["event_id"] for event in jump["events"]], jump["offset"]) == ([second_ids[0]], 3)
    after = client.get(f"/api/chats/{first}/events?after={switch_id}&limit=5").get_json()
    assert [event["event_id"] for event in after["events"]] == second_ids

    # A detail fetch resolves the segment by event id; the chip has no payload.
    detail = client.get(f"/api/chats/{first}/events/{first_ids[1]}/detail")
    assert detail.status_code == 200 and detail.get_json()["output"] == "z" * 900
    assert client.get(f"/api/chats/{first}/events/{switch_id}/detail").status_code == 404

    # The archived segment was loaded (and cached) rather than watched; the live one is watched.
    state = state_of(app)
    assert set(state.loaders) == {first} and set(state.watchers) == {second}
    # An archived member's id names no chat of its own.
    assert client.get(f"/api/chats/{second}/events").status_code == 404


def test_a_two_member_chats_subagent_reads_resolve_by_member(client: FlaskClient, app: Flask, tmp_path: Path) -> None:
    first, second = _two_member_chat(app, tmp_path)
    archived = client.get(f"/api/chats/{first}/agents/{first}/subagents/s1/events")
    live = client.get(f"/api/chats/{first}/agents/{second}/subagents/s1/events")
    stranger = client.get(f"/api/chats/{first}/agents/agent-stranger/subagents/s1/events")
    assert (archived.status_code, live.status_code) == (200, 200)
    assert archived.get_json() == {"events": [], "metadata": None}
    assert stranger.status_code == 404
    assert stranger.get_json()["detail"] == f"Chat '{first}' has no agent 'agent-stranger'"


def _recurring_chat_of_three_agents(app: Flask, tmp_path: Path, unlisted: frozenset[int] = frozenset()) -> list[str]:
    """A chat whose record lists three claude agents, each with one user turn: two of a first recurrence, both
    archived, then the first of a second recurrence, numbered 2, which runs. mngr lists every agent but those at the
    1-based places in ``unlisted``. Returns the three ids in order."""
    agent_ids = [f"agent-{uuid4().hex}" for _ in range(3)]
    recurrence_labels = [
        {RECURRENCE_ID_LABEL_KEY: f"recurrence-{agent_ids[0]}", RECURRENCE_SEQ_LABEL_KEY: "1"},
        {RECURRENCE_ID_LABEL_KEY: f"recurrence-{agent_ids[0]}", RECURRENCE_SEQ_LABEL_KEY: "1"},
        {RECURRENCE_ID_LABEL_KEY: f"recurrence-{agent_ids[2]}", RECURRENCE_SEQ_LABEL_KEY: "2"},
    ]
    manager: AgentManager = state_of(app).agent_manager
    for seq, (agent_id, labels) in enumerate(zip(agent_ids, recurrence_labels, strict=True), start=1):
        if seq in unlisted:
            continue
        is_archived = seq < 3
        name = f"archived-{seq}-Chat-1-{agent_id}" if is_archived else "Chat-1"
        state_dir = _track_claude_agent(app, agent_id, name, tmp_path / f"config-{seq}")
        _write_claude_session(
            tmp_path / f"config-{seq}", f"session-{seq}", [_user_event(f"u-{seq}", "2026-09-01T12:00:00Z", "Run")]
        )
        (state_dir / "claude_session_id_history").write_text(f"session-{seq}\n")
        with manager._lock:
            agent = manager._agents[agent_id]
            manager._agents[agent_id] = agent.model_copy_update(
                to_update(agent.field_ref().state, "STOPPED" if is_archived else "RUNNING"),
                to_update(agent.field_ref().labels, labels),
            )
    manager._chat_record_store.write(
        ChatRecord(
            chat_id=ChatId(agent_ids[0]),
            agents=(
                make_chat_agent_entry(1, agent_ids[0], is_archived=True, final_event_count=1),
                make_chat_agent_entry(2, agent_ids[1], is_archived=True, final_event_count=1),
                make_chat_agent_entry(3, agent_ids[2], is_archived=False),
            ),
        )
    )
    manager.refresh_chat_records()
    return agent_ids


def _switches(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event["type"] == "agent_switch"]


def test_a_recurring_chats_read_draws_the_divider_where_its_second_recurrence_begins(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """The switch into the first agent of a recurrence carries that agent's number and the time its record entry began;
    a switch inside a recurrence carries nothing."""
    first, _second, third = _recurring_chat_of_three_agents(app, tmp_path)

    events = client.get(f"/api/chats/{first}/events").get_json()["events"]

    inside, into_the_second = _switches(events)
    assert "recurrence_start" not in inside
    assert into_the_second["to_agent_id"] == third
    assert into_the_second["recurrence_start"] == {"recurrence": 2, "started_at": "2026-09-01T12:03:00+00:00"}


def test_a_recurring_chats_divider_is_decided_from_the_agents_mngr_still_lists(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """An agent mngr no longer lists has no segment, and the divider is drawn between the agents that are left."""
    first, _gone, third = _recurring_chat_of_three_agents(app, tmp_path, unlisted=frozenset({2}))

    events = client.get(f"/api/chats/{first}/events").get_json()["events"]

    (switch,) = _switches(events)
    assert (switch["from_agent_id"], switch["to_agent_id"]) == (first, third)
    assert switch["recurrence_start"] == {"recurrence": 2, "started_at": "2026-09-01T12:03:00+00:00"}


def _streamed_by_switch(state: ChatAppState, chat_id: str, retiring_seq: int) -> list[dict[str, Any]]:
    """What a page streaming the chat is sent when the switch that retired ``retiring_seq`` is published, its
    successor already on the record."""
    stream = state.event_queues.register(chat_id)
    try:
        publish_switch(state, ChatId(chat_id), retiring_seq, lambda: None)
        sent = [stream.get_nowait() for _ in range(stream.qsize())]
    finally:
        state.event_queues.unregister(chat_id, stream)
    events = [event for event in sent if event is not None]
    if len(events) != len(sent):
        raise AssertionError("the switch ended the page's stream")
    return events


def test_a_switch_whose_retiring_agent_mngr_no_longer_lists_streams_from_the_event_its_answer_names(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """A switch streams its successor from the marker that begins the successor's segment, and a recurrence's
    ``opening_event_id`` names that marker, which a read holds, also when mngr no longer lists the retiring agent and a
    read has no segment of it."""
    first, _gone, third = _recurring_chat_of_three_agents(app, tmp_path, unlisted=frozenset({2}))
    opening_event_id = state_of(app).agent_manager.opening_event_id_of_switch(ChatId(first), 2)

    streamed = _streamed_by_switch(state_of(app), first, 2)

    after_the_opening = client.get(f"/api/chats/{first}/events?after={opening_event_id}").get_json()["events"]
    assert [(event["type"], event["event_id"]) for event in _switches(streamed)] == [
        ("agent_switch", opening_event_id)
    ]
    assert [event["agent_id"] for event in streamed] == [third, third]
    assert [event["agent_id"] for event in after_the_opening] == [third]


def test_a_switch_into_a_segment_that_begins_the_read_streams_the_successors_events(
    app: Flask, tmp_path: Path
) -> None:
    """A switch streams its successor's events at the commit, as a read holds them. When mngr lists no agent of the
    chat before the successor, a read has no marker before its segment, which begins the transcript, and the
    switch streams that segment from its start; a recurrence's ``opening_event_id`` then names no event."""
    first, _gone, third = _recurring_chat_of_three_agents(app, tmp_path, unlisted=frozenset({1, 2}))

    streamed = _streamed_by_switch(state_of(app), first, 2)

    assert [(event["type"], event["agent_id"]) for event in streamed] == [("user_message", third)]
    assert state_of(app).agent_manager.opening_event_id_of_switch(ChatId(first), 2) is None


def test_a_routine_reads_nothing_after_the_switch_of_a_record_not_moved_yet_until_the_record_moves(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """A commit whose record could not move answers on the switch the chat's transcript will hold. A routine reading
    after it reads nothing while the record still runs the chat on the previous agent, so it waits rather than taking
    the previous recurrence's reply, and reads the next agent's turn once the record has moved."""
    first, second, third = _recurring_chat_of_three_agents(app, tmp_path)
    manager = state_of(app).agent_manager
    moved = manager._chat_record_store.read(ChatId(first))
    assert moved is not None
    unmoved = moved.model_copy_update(
        to_update(moved.field_ref().agents, (moved.agents[0], make_chat_agent_entry(2, second, is_archived=False)))
    )
    manager._chat_record_store.write(unmoved)
    manager.refresh_chat_records()

    opening_event_id = manager.opening_event_id_of_switch(ChatId(first), 2)
    while_unmoved = client.get(f"/api/chats/{first}/events?after={opening_event_id}").get_json()["events"]
    manager._chat_record_store.write(moved)
    manager.refresh_chat_records()
    once_moved = client.get(f"/api/chats/{first}/events?after={opening_event_id}").get_json()["events"]

    assert opening_event_id == f"{first}:switch:2"
    assert while_unmoved == []
    assert [event["agent_id"] for event in once_moved] == [third]


def _recording_app(tmp_path: Path) -> tuple[Flask, Path]:
    """An app whose manager records sends instead of reaching mngr and logs the mngr argv it would run."""
    return _recording_app_over(tmp_path, RecordingMngrMessenger())


def _recording_app_over(tmp_path: Path, messenger: RecordingMngrMessenger) -> tuple[Flask, Path]:
    """``_recording_app`` whose sends go to ``messenger``."""
    mngr_binary, log_path = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=messenger, mngr_binary=mngr_binary, chat_files_root=tmp_path
    )
    # The successor's create runs in the primary agent's work dir, which the isolation fixture only names.
    Path(os.environ["MNGR_AGENT_WORK_DIR"]).mkdir(parents=True, exist_ok=True)
    state = build_test_state(agent_manager=manager)
    manager.note_agent_list_known()
    return create_application(state), log_path


def _converging_claude_chat(
    app: Flask, tmp_path: Path, phase: HandoffPhase, model_pick: ModelPick | None = None
) -> tuple[str, str]:
    """A running claude chat of one agent whose record carries a handoff in ``phase``; returns the two agent ids."""
    first, successor = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    state_dir = _track_claude_agent(app, first, "Chat-1", tmp_path / "claude_config")
    _write_claude_session(
        tmp_path / "claude_config", "one-session", [_user_event("u-1", "2026-01-01T00:00:00Z", "hi")]
    )
    (state_dir / "claude_session_id_history").write_text("one-session\n")
    manager: AgentManager = state_of(app).agent_manager
    manager._chat_record_store.write(
        ChatRecord(
            chat_id=ChatId(first),
            agents=(make_chat_agent_entry(1, first, is_archived=False),),
            handoff=make_chat_handoff_record(
                retiring_seq=1, next_agent_id=successor, phase=phase, model_pick=model_pick
            ),
        )
    )
    manager.refresh_chat_records()
    return first, successor


def test_a_converging_chat_carries_the_model_it_was_switched_to(tmp_path: Path) -> None:
    # The model bar reads the pick off the chat while the switch runs: the pushed live choice is the
    # agent the chat is leaving until the harness on the far side has taken the pick, so a page with
    # no armed switch of its own to name it -- one reloaded mid-switch -- has only this.
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    pick = ModelPick(model_id="gpt-6-astra", effort="high", fast=False)
    first, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING, model_pick=pick)
    listed = client.get("/api/chats").get_json()["chats"]
    assert listed[0]["handoff"]["model_pick"] == {"model_id": "gpt-6-astra", "effort": "high", "fast": False}

    # A switch that picked no model leaves the bar on the live choice.
    other, _ = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)
    listed = client.get("/api/chats").get_json()["chats"]
    assert [chat["handoff"]["model_pick"] for chat in listed if chat["chat_id"] == other] == [None]


def test_an_interrupt_waits_out_a_landed_handoffs_deliveries_and_then_stops_the_successor(tmp_path: Path) -> None:
    """Once the successor is the chat's agent the page offers Stop; the route holds it until the switch has
    delivered everything it owes the successor, so the restart cannot race a delivery, then interrupts."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SWITCHING)
    _track_claude_agent(app, successor, "Chat-1", tmp_path / "claude_config")
    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    landed = record.model_copy_update(
        to_update(
            record.field_ref().agents,
            (
                make_chat_agent_entry(1, first, is_archived=True),
                make_chat_agent_entry(2, successor, is_archived=False),
            ),
        )
    )
    manager._chat_record_store.write(landed)
    manager.refresh_chat_records()
    listed = client.get("/api/chats").get_json()["chats"]
    assert [(chat["handoff"]["has_landed"], chat["active_agent"]["agent_id"]) for chat in listed] == [
        (True, successor)
    ]

    restarted = FinishedProcess(
        returncode=0, stdout="Restarted", stderr="", command=("mngr",), is_output_already_logged=False
    )
    answers: list[int] = []
    with patch("imbue.chat.server.run_local_command_modern_version", return_value=restarted) as run:
        interrupter = ObservableThread(
            target=lambda: answers.append(client.post(f"/api/chats/{first}/interrupt").status_code),
            name="interrupter",
        )
        interrupter.start()
        interrupter.join(timeout=0.3)
        assert interrupter.is_alive() and answers == [] and run.call_count == 0
        manager._chat_record_store.write(landed.model_copy_update(to_update(landed.field_ref().handoff, None)))
        manager.refresh_chat_records()
        interrupter.join(timeout=10.0)
    assert answers == [200]
    assert run.call_args.kwargs["command"][:3] == ["mngr", "start", successor]


def test_an_interrupt_restarts_the_agent_its_chat_runs_on_once_it_finds_no_switch_never_the_retired_one(
    tmp_path: Path,
) -> None:
    """A switch, a recurrence's included, can finish between the interrupt's arrival and its check for a switch in
    flight; the agent it restarts is the one the chat runs on after that check, never the agent the switch retired
    and stopped."""
    app, _log_path = _recording_app(tmp_path)
    first, successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SWITCHING)
    _track_claude_agent(app, successor, "Chat-1", tmp_path / "claude_config")
    manager: AgentManager = state_of(app).agent_manager
    switched = ChatRecord(
        chat_id=ChatId(first),
        agents=(
            make_chat_agent_entry(1, first, is_archived=True),
            make_chat_agent_entry(2, successor, is_archived=False),
        ),
    )

    def finish_the_switch(_chat_id: str) -> None:
        manager._chat_record_store.write(switched)
        manager.refresh_chat_records()

    with (
        patch("imbue.chat.server._wait_for_landed_switch", side_effect=finish_the_switch),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as run,
    ):
        response = app.test_client().post(f"/api/chats/{first}/interrupt")

    assert response.status_code == 200
    assert [call.kwargs["command"][:3] for call in run.call_args_list] == [["mngr", "start", successor]]


def test_a_converging_chat_holds_sends_answers_409_to_the_verbs_and_can_be_cancelled(tmp_path: Path) -> None:
    app, log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)

    held = client.post(f"/api/chats/{first}/message", json={"message": "and this", "message_id": "m-2"})
    assert held.status_code == 202
    assert held.get_json() == {"status": "held", "phase": "summarizing"}

    for suffix in ("stop", "start", "interrupt", "flush-queue", "drain-to-composer", "model"):
        refused = client.post(f"/api/chats/{first}/{suffix}", json={})
        assert refused.status_code == 409, suffix
        sentence = "This chat is still moving to Codex. Wait for it to finish."
        assert refused.get_json() == {
            "detail": sentence,
            "user_facing_message": sentence,
            "routine": True,
            "phase": "summarizing",
        }
    again = client.post(f"/api/chats/{first}/handoff", json={"account_id": "acct-openai", "message": "again"})
    assert again.status_code == 409
    listed = client.get("/api/chats").get_json()["chats"]
    assert [(chat["chat_id"], chat["status"], chat["handoff"]["phase"]) for chat in listed] == [
        (first, "working", "summarizing")
    ]
    # The page renders the held messages and the phase text from the snapshot, so both ride it.
    assert listed[0]["handoff"]["target_harness"] == "codex"
    assert [(held["message_id"], held["text"]) for held in listed[0]["handoff"]["held_sends"]] == [
        ("trigger-1", "Carry on in Codex"),
        ("m-2", "and this"),
    ]
    # The chat still reads from the agent it is leaving.
    assert client.get(f"/api/chats/{first}/events").get_json()["total"] == 1

    cancelled = client.post(f"/api/chats/{first}/handoff/cancel")
    assert cancelled.status_code == 200
    assert cancelled.get_json() == {"status": "cancelled", "returned_block": "Carry on in Codex"}
    manager: AgentManager = state_of(app).agent_manager
    assert manager.get_handoff_state(ChatId(first)) is None
    # The held send went to the agent the chat stayed on, through the ordinary send path.
    messenger = manager._messenger
    assert isinstance(messenger, RecordingMngrMessenger)
    wait_for(lambda: (first, "and this") in messenger.sent, timeout=5.0)
    assert client.post(f"/api/chats/{first}/handoff/cancel").status_code == 400
    assert not log_path.exists()


def test_a_visitors_send_to_a_converging_chat_is_held_prefixed_and_listed_as_theirs_without_the_prefix(
    tmp_path: Path,
) -> None:
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)

    held = client.post(
        f"/api/chats/{first}/message",
        json={"message": "and this", "message_id": "m-2"},
        headers={IDENTITY_HEADER: _VISITOR.model_dump_json(exclude_none=True)},
    )
    assert held.status_code == 202

    # The successor is handed the prefix; the page, which draws the held send under its sender, is handed the words
    # and who the sender is.
    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    assert [held_send.text for held_send in record.handoff.held_sends] == ["Carry on in Codex", "[from: bob] and this"]
    listed = client.get("/api/chats").get_json()["chats"]
    assert [
        {key: held_send[key] for key in ("message_id", "text", "author", "author_name")}
        for held_send in listed[0]["handoff"]["held_sends"]
    ] == [
        {"message_id": "trigger-1", "text": "Carry on in Codex", "author": None, "author_name": None},
        {"message_id": "m-2", "text": "and this", "author": "user:user-bob-4471", "author_name": "bob"},
    ]


def test_a_secret_request_notice_to_a_converging_chat_is_held_as_a_script_send(tmp_path: Path) -> None:
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)

    filed = client.post(
        "/api/secret-requests",
        json={"chat_id": first, "file": "svc", "variables": ["SVC_TOKEN"], "rationale": "to call the widget API"},
    )
    assert filed.status_code == 201, filed.get_data(as_text=True)
    request_id = filed.get_json()["request_id"]
    submitted = client.post(f"/api/secret-requests/{request_id}/submit", json={"values": {"SVC_TOKEN": "v"}})
    assert submitted.status_code == 200, submitted.get_data(as_text=True)
    assert submitted.get_json()["is_notice_delivered"] is True

    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    [trigger, notice] = record.handoff.held_sends
    assert trigger.message_id == "trigger-1"
    assert notice.origin is HeldSendOrigin.SCRIPT
    assert notice.text.startswith("Secret stored: ") and f"request_id: {request_id}" in notice.text
    # Held for the successor: the agent the chat is leaving receives nothing.
    messenger = manager._messenger
    assert isinstance(messenger, RecordingMngrMessenger)
    assert messenger.sent == []


def test_the_handoff_route_refuses_the_wrong_targets_and_answers_404_for_no_chat(
    tmp_path: Path, signed_in_account: str
) -> None:
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first = f"agent-{uuid4().hex}"
    state_dir = _track_claude_agent(app, first, "Chat-1", tmp_path / "claude_config")
    assert state_dir.exists()
    seed_agent_state(state_of(app).agent_manager, first, name="Chat-1", labels={"account": signed_in_account})

    missing = client.post(
        f"/api/chats/agent-{uuid4().hex}/handoff", json={"account_id": signed_in_account, "message": "x"}
    )
    assert missing.status_code == 404
    unknown_account = client.post(f"/api/chats/{first}/handoff", json={"account_id": "acct-nope", "message": "x"})
    assert unknown_account.status_code == 400
    own_account = client.post(f"/api/chats/{first}/handoff", json={"account_id": signed_in_account, "message": "x"})
    assert own_account.status_code == 400
    assert "already runs on account" in own_account.get_json()["detail"]
    assert own_account.get_json()["user_facing_message"] == "This chat already runs on that account."
    assert own_account.get_json()["routine"] is True
    assert unknown_account.get_json()["user_facing_message"] == (
        "That account is signed out. Sign in to it again, or pick another one."
    )
    assert client.post(f"/api/chats/{first}/handoff/retry", json={"account_id": signed_in_account}).status_code == 400


def test_a_switch_stamps_the_chat_as_told_of_every_removal_made_before_its_successor_was_created(
    tmp_path: Path,
) -> None:
    """The successor reads the memory index as it starts, so once the switch commits, the chat counts from just
    before the successor's create rather than from an earlier agent's stamp."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, successor = _converging_claude_chat(app, tmp_path, HandoffPhase.FAILED)
    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    manager._chat_record_store.write(
        record.model_copy_update(
            to_update(
                record.field_ref().handoff,
                record.handoff.model_copy_update(
                    to_update(record.handoff.field_ref().held_sends, ()),
                    to_update(record.handoff.field_ref().prompt, "the stored prompt"),
                ),
            )
        )
    )
    manager.refresh_chat_records()
    manager.record_told_of_removals(ChatId(first), 1000.0)
    openai_id, _ = mint_account_dir()
    commit_account(openai_id, "openai", "OpenAI")

    before_retry = time.time()
    assert client.post(f"/api/chats/{first}/handoff/retry", json={"account_id": openai_id}).status_code == 202
    wait_for(lambda: manager.get_handoff_state(ChatId(first)) is None, timeout=15.0)
    after_commit = time.time()

    told_at = manager.removals_heard_since(ChatId(first))
    assert told_at is not None and before_retry <= told_at <= after_commit
    active = manager.get_active_agent_info(ChatId(first))
    assert active is not None and active.id == successor


def test_a_failed_handoff_retries_the_create_through_the_route(tmp_path: Path) -> None:
    app, log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, successor = _converging_claude_chat(app, tmp_path, HandoffPhase.FAILED)
    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    manager._chat_record_store.write(
        record.model_copy_update(
            to_update(
                record.field_ref().handoff,
                record.handoff.model_copy_update(
                    to_update(record.handoff.field_ref().held_sends, ()),
                    to_update(record.handoff.field_ref().prompt, "the stored prompt"),
                    to_update(record.handoff.field_ref().error, "mngr create exited with code 3"),
                ),
            )
        )
    )
    manager.refresh_chat_records()
    openai_id, _ = mint_account_dir()
    commit_account(openai_id, "openai", "OpenAI")
    listed = client.get("/api/chats").get_json()["chats"]
    assert [(chat["status"], chat["handoff"]["error"]) for chat in listed] == [
        ("error", "mngr create exited with code 3")
    ]

    retried = client.post(f"/api/chats/{first}/handoff/retry", json={"account_id": openai_id})
    assert retried.status_code == 202
    assert retried.get_json() == {"status": "converging", "phase": "switching"}
    wait_for(lambda: manager.get_handoff_state(ChatId(first)) is None, timeout=15.0)
    argv = log_path.read_text().splitlines()
    verbs = [line.split(" ")[0] for line in argv]
    assert verbs[0] == "rename" and sorted(verbs[1:]) == ["create", "stop"]
    create = argv[verbs.index("create")]
    assert f"--id {successor}" in create and "--type codex" in create
    listed_after = client.get("/api/chats").get_json()["chats"]
    assert [(chat["chat_id"], chat["active_agent"]["agent_id"], chat["agent_ids"]) for chat in listed_after] == [
        (first, successor, [first, successor])
    ]


def test_a_chat_restarting_on_another_account_holds_sends_refuses_the_verbs_and_cannot_be_cancelled(
    tmp_path: Path, signed_in_account: str
) -> None:
    app, log_path = _recording_app(tmp_path)
    client = app.test_client()
    first = f"agent-{uuid4().hex}"
    _track_claude_agent(app, first, "Chat-1", tmp_path / "claude_config")
    manager: AgentManager = state_of(app).agent_manager
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": signed_in_account})
    second, _ = mint_account_dir()
    commit_account(second, "anthropic", "Anthropic")
    manager._chat_record_store.write(
        ChatRecord(
            chat_id=ChatId(first),
            agents=(make_chat_agent_entry(1, first, is_archived=False, account_id=signed_in_account),),
            rebind=make_chat_rebind_record(agent_id=first, target_account_id=second),
        )
    )
    manager.refresh_chat_records()

    held = client.post(f"/api/chats/{first}/message", json={"message": "and this", "message_id": "m-2"})
    assert held.status_code == 202 and held.get_json() == {"status": "held", "phase": "restarting"}
    for suffix in ("stop", "start", "interrupt", "drain-to-composer", "model"):
        refused = client.post(f"/api/chats/{first}/{suffix}", json={})
        assert refused.status_code == 409, suffix
        sentence = "This chat is still moving to Anthropic 2 (Claude Code). Wait for it to finish."
        assert refused.get_json() == {
            "detail": sentence,
            "user_facing_message": sentence,
            "routine": True,
            "phase": "restarting",
        }
    cancelled = client.post(f"/api/chats/{first}/handoff/cancel")
    assert cancelled.status_code == 409
    assert "couldn't be called off" in cancelled.get_json()["user_facing_message"]
    listed = client.get("/api/chats").get_json()["chats"]
    assert [
        (chat["status"], chat["handoff"]["kind"], chat["handoff"]["phase"], chat["handoff"]["target_label"])
        for chat in listed
    ] == [("working", "rebind", "restarting", "Anthropic 2 (Claude Code)")]
    assert [(held["message_id"], held["text"]) for held in listed[0]["handoff"]["held_sends"]] == [
        ("trigger-1", "Carry on on the other account"),
        ("m-2", "and this"),
    ]
    assert not log_path.exists()


def test_the_switch_route_rebinds_a_chat_to_an_account_on_its_own_lane(tmp_path: Path, signed_in_account: str) -> None:
    """The rebind through the route, with a model picked for it: the pick reaches the agent once it is back on the
    new account, ahead of the message the user switched with."""
    app, log_path = _recording_app(tmp_path)
    client = app.test_client()
    first = f"agent-{uuid4().hex}"
    state_dir = _track_claude_agent(app, first, "Chat-1", tmp_path / "claude_config")
    (state_dir / "claude_session_id_history").write_text("one-session\n")
    _write_claude_session(
        tmp_path / "claude_config", "one-session", [_user_event("u-1", "2026-01-01T00:00:00Z", "hi")]
    )
    manager: AgentManager = state_of(app).agent_manager
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": signed_in_account})
    second, _ = mint_account_dir()
    commit_account(second, "anthropic", "Anthropic")

    switched = client.post(
        f"/api/chats/{first}/handoff",
        json={
            "account_id": second,
            "message": "Carry on here",
            "message_id": "m-1",
            "model": {"model_id": "sonnet[1m]", "effort": "medium", "fast": False},
        },
    )
    assert switched.status_code == 202
    assert switched.get_json() == {
        "status": "converging",
        "kind": "rebind",
        "phase": "restarting",
        "returned_block": "",
    }
    wait_for(lambda: manager.get_handoff_state(ChatId(first)) is None, timeout=15.0)

    argv = log_path.read_text().splitlines()
    assert argv == ["stop Chat-1", f"label {first} --label account={second}", "start Chat-1 --no-resume"]
    listed = client.get("/api/chats").get_json()["chats"]
    assert [(chat["chat_id"], chat["active_agent"]["account_id"], chat["agent_ids"]) for chat in listed] == [
        (first, second, [first])
    ]
    # The env file names the new account and the session file moved into its folder.
    assert f"CLAUDE_CONFIG_DIR={account_dir(second)}" in (state_dir / "env").read_text()
    assert list((account_dir(second) / "projects").rglob("one-session.jsonl"))
    messenger = manager._messenger
    assert isinstance(messenger, RecordingMngrMessenger)
    wait_for(lambda: (first, "Carry on here") in messenger.sent, timeout=5.0)
    assert [(agent, text.split("\n", 1)[0]) for agent, text in messenger.sent] == [
        (first, "/model sonnet[1m]"),
        (first, "/effort medium"),
        (first, "/fast off"),
        (first, "<account-switch-note>"),
        (first, "Carry on here"),
    ]
    # The chat still reads its transcript, now from the new account's folder.
    assert client.get(f"/api/chats/{first}/events").get_json()["total"] == 1


def test_the_event_fan_out_is_keyed_by_chat(app: Flask, tmp_path: Path) -> None:
    """A page's stream is registered under the chat id, so the successor's events reach it after a switch."""
    first, second = _two_member_chat(app, tmp_path)
    state = state_of(app)
    assert state.agent_manager.chat_id_of_agent(second) == ChatId(first)
    assert state.agent_manager.chat_id_of_agent(first) == ChatId(first)
    # An event of an agent with no resident watcher, and a chat-level chip, both pass the main-session filter.
    assert state.is_main_session_event({"type": "agent_switch", "agent_id": second}) is True
    assert (
        state.is_main_session_event({"type": "user_message", "agent_id": "agent-untracked", "session_id": "s"}) is True
    )


def _intake(client: FlaskClient, **fields: object) -> Any:
    return client.post("/api/chats/intake", json=fields)


def _token_of(path: str) -> str:
    return parse_qs(urlparse(path).query)["intake"][0]


def _chat_id_of(path: str) -> str:
    return parse_qs(urlparse(path).query)["chat"][0]


def _signed_out_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[AgentManager, FlaskClient]:
    """A chat app with nothing signed in whose agent list is known: an intake cannot launch a chat, so a new one
    awaits its first send."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    return manager, create_application(build_test_state(agent_manager=manager)).test_client()


def test_intake_is_not_ready_until_the_agent_list_is_known() -> None:
    manager = AgentManager.build(WebSocketBroadcaster())
    test_client = create_application(build_test_state(agent_manager=manager)).test_client()
    response = test_client.post("/api/chats/intake", json={"message": "hi", "target": "new_chat"})
    assert response.status_code == 503


def test_intake_to_an_explicit_chat_the_app_does_not_list_is_not_found(client: FlaskClient) -> None:
    response = _intake(client, message="hi", target="chat", chat_id="agent-nobody")
    assert response.status_code == 404


def test_intake_sends_to_the_named_chat_and_answers_its_path(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A send an intake finishes on the server: the text reaches the agent through the ordinary send path (awaited
    here, so the answer says it landed) and the path is the chat's selection alone."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000123", "test-agent", tmp_path / "claude_config")

    response = _intake(
        client,
        message="Carry on",
        target="chat",
        chat_id="agent-00000000000000000000000000000123",
        is_delivery_awaited=True,
        client_id="c1",
    )

    assert response.status_code == 200
    assert response.get_json() == {"path": "/?chat=agent-00000000000000000000000000000123"}
    assert messenger.sent == [("agent-00000000000000000000000000000123", "Carry on")]


def test_intake_holds_a_draft_for_the_chat_the_window_shows_until_the_root_applies_it(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``current_chat`` reads the window's path; a draft is never sent by the server but held under a token the
    root applies once, taking the text for the composer; a second apply finds nothing."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000123", "test-agent", tmp_path / "claude_config")

    response = _intake(
        client,
        message="Draw me a seal",
        target="current_chat",
        is_draft="true",
        window_path="/?chat=agent-00000000000000000000000000000123",
    )

    assert response.status_code == 200
    path = response.get_json()["path"]
    token = _token_of(path)
    assert path == f"/?chat=agent-00000000000000000000000000000123&intake={token}"
    held = client.get(f"/api/chats/intakes/{token}")
    assert held.status_code == 200
    assert held.get_json() == {
        "message": "Draw me a seal",
        "is_draft": True,
        "needs_pick": False,
        "hint": None,
        "chat_id": "agent-00000000000000000000000000000123",
    }
    applied = client.post(f"/api/chats/intakes/{token}/apply", json={})
    assert applied.status_code == 200
    assert applied.get_json() == {
        "path": "/?chat=agent-00000000000000000000000000000123",
        "chat_id": "agent-00000000000000000000000000000123",
        "composer_text": "Draw me a seal",
        "first_message": None,
        "hint": None,
    }
    assert client.get(f"/api/chats/intakes/{token}").status_code == 404
    assert client.post(f"/api/chats/intakes/{token}/apply", json={}).status_code == 404


def test_intake_current_chat_falls_back_to_the_most_recently_messaged_chat(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "first", tmp_path / "claude_config")
    _track_claude_agent(app, "agent-00000000000000000000000000000002", "second", tmp_path / "claude_config")
    agent_manager: AgentManager = state_of(app).agent_manager
    agent_manager.record_message_sent(ChatId("agent-00000000000000000000000000000002"))

    response = _intake(client, message="Draft", target="current_chat", is_draft=True, window_path="/")

    assert response.status_code == 200
    assert response.get_json()["path"].startswith("/?chat=agent-00000000000000000000000000000002&intake=")


def test_making_a_chat_the_main_chat_stars_it_and_refuses_a_helper_or_an_unknown_chat(
    app: Flask, client: FlaskClient
) -> None:
    agent_manager = state_of(app).agent_manager
    seed_agent_state(agent_manager, "agent-00000000000000000000000000000001", name="first")
    seed_agent_state(agent_manager, "agent-00000000000000000000000000000002", name="second")
    seed_agent_state(
        agent_manager, "agent-00000000000000000000000000000003", name="helper", labels={"agent_created": "true"}
    )

    starred = client.post("/api/chats/agent-00000000000000000000000000000002/make-main")
    helper = client.post("/api/chats/agent-00000000000000000000000000000003/make-main")
    unknown = client.post("/api/chats/agent-00000000000000000000000000000009/make-main")

    assert starred.status_code == 200
    assert client.get("/api/chats").get_json()["main_chat_id"] == "agent-00000000000000000000000000000002"
    assert helper.status_code == 409
    assert unknown.status_code == 404
    assert agent_manager.get_main_chat_id() == ChatId("agent-00000000000000000000000000000002")


def test_intake_current_chat_falls_back_to_the_main_chat_over_a_more_recently_messaged_one(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A text typed where no chat is on screen goes to the welcome chat, even while it still awaits its first send."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    welcome_id = _seeded_chat_id(state_of(app).agent_manager)
    _track_claude_agent(app, "agent-00000000000000000000000000000002", "second", tmp_path / "claude_config")
    state_of(app).agent_manager.record_message_sent(ChatId("agent-00000000000000000000000000000002"))

    response = _intake(client, message="Draft", target="current_chat", is_draft=True, window_path="/")

    assert response.status_code == 200
    assert response.get_json()["path"].startswith(f"/?chat={welcome_id}&intake=")


def test_intake_with_several_chats_to_choose_from_holds_the_choice_for_the_picker(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``chat_selector`` over two chats: the answer is the picker's path, the held intake says a pick is needed, a
    pick of nothing (or of a chat that cannot take a message) is refused, and a pick of a chat finishes the send."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "first", tmp_path / "claude_config")
    _track_claude_agent(app, "agent-00000000000000000000000000000002", "second", tmp_path / "claude_config")

    response = _intake(client, message="Carry on", target="chat_selector")

    assert response.status_code == 200
    token = _token_of(response.get_json()["path"])
    assert response.get_json()["path"] == f"/?intake={token}"
    assert client.get(f"/api/chats/intakes/{token}").get_json()["needs_pick"] is True
    assert client.post(f"/api/chats/intakes/{token}/apply", json={}).status_code == 400
    applied = client.post(
        f"/api/chats/intakes/{token}/apply", json={"chat_id": "agent-00000000000000000000000000000002"}
    )
    assert applied.status_code == 200
    assert applied.get_json() == {
        "path": "/?chat=agent-00000000000000000000000000000002",
        "chat_id": "agent-00000000000000000000000000000002",
        "composer_text": None,
        "first_message": None,
        "hint": None,
    }
    wait_for(lambda: messenger.sent == [("agent-00000000000000000000000000000002", "Carry on")], timeout=10.0)


def test_intake_with_one_chat_sends_to_it_without_a_pick(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "only", tmp_path / "claude_config")

    response = _intake(client, message="Carry on", target="chat_selector", is_delivery_awaited=True)

    assert response.status_code == 200
    assert response.get_json() == {"path": "/?chat=agent-00000000000000000000000000000001"}
    assert messenger.sent == [("agent-00000000000000000000000000000001", "Carry on")]


def test_intake_main_chat_sends_to_the_main_chat_over_a_more_recently_messaged_one(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The launcher's Enter: a text sent to ``main_chat`` lands in the main chat, with no pick among several."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "first", tmp_path / "claude_config")
    _track_claude_agent(app, "agent-00000000000000000000000000000002", "second", tmp_path / "claude_config")
    agent_manager: AgentManager = state_of(app).agent_manager
    assert agent_manager.make_main_chat(ChatId("agent-00000000000000000000000000000001"))
    agent_manager.record_message_sent(ChatId("agent-00000000000000000000000000000002"))

    response = _intake(client, message="Carry on", target="main_chat", is_delivery_awaited=True)

    assert response.status_code == 200
    assert response.get_json() == {"path": "/?chat=agent-00000000000000000000000000000001"}
    assert messenger.sent == [("agent-00000000000000000000000000000001", "Carry on")]


def test_intake_main_chat_with_no_chats_falls_back_to_a_new_chat(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no chat to be the main chat, a ``main_chat`` intake follows the ``new_chat`` rules: here a draft
    mints a chat awaiting its first send and holds the text for its composer."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_manager: AgentManager = state_of(app).agent_manager

    response = _intake(client, message="Draw me a seal", target="main_chat", is_draft="true")

    assert response.status_code == 200
    path = response.get_json()["path"]
    token = _token_of(path)
    provisional = agent_manager.get_provisional_chat(_chat_id_of(path))
    assert provisional is not None
    assert provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    applied = client.post(f"/api/chats/intakes/{token}/apply", json={})
    assert applied.get_json()["composer_text"] == "Draw me a seal"


def test_intake_dismissed_picker_drops_the_intake(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "first", tmp_path / "claude_config")
    _track_claude_agent(app, "agent-00000000000000000000000000000002", "second", tmp_path / "claude_config")
    token = _token_of(_intake(client, message="x", target="chat_selector").get_json()["path"])

    assert client.delete(f"/api/chats/intakes/{token}").status_code == 204
    assert client.get(f"/api/chats/intakes/{token}").status_code == 404
    assert client.delete("/api/chats/intakes/never-minted").status_code == 204


def test_intake_new_chat_with_an_account_creates_the_chat_with_the_text_as_its_first_message(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-00000000000000000000000000000123")
    _register_agent(app, "agent-00000000000000000000000000000123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager

    response = _intake(client, message="Teach me", target="new_chat")

    assert response.status_code == 200
    path = response.get_json()["path"]
    assert path.startswith("/?chat=agent-") and "intake" not in path
    chat_id = _chat_id_of(path)
    provisional = agent_manager.get_provisional_chat(chat_id)
    assert provisional is not None
    assert provisional.phase is ProvisionalChatPhase.CREATING
    assert provisional.message == "Teach me"


def test_intake_new_chat_draft_mints_a_chat_awaiting_its_first_send_and_holds_the_draft(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signed_in_account: str
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_manager: AgentManager = state_of(app).agent_manager

    response = _intake(client, message="Draw me a seal", target="new_chat", is_draft="true")

    assert response.status_code == 200
    path = response.get_json()["path"]
    token = _token_of(path)
    chat_id = _chat_id_of(path)
    provisional = agent_manager.get_provisional_chat(chat_id)
    assert provisional is not None
    assert provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    assert provisional.is_seeded is False
    assert provisional.account_id == signed_in_account
    assert provisional.name == "Chat 1"
    applied = client.post(f"/api/chats/intakes/{token}/apply", json={})
    assert applied.get_json()["composer_text"] == "Draw me a seal"
    assert applied.get_json()["first_message"] is None


def test_intake_new_chat_with_nothing_signed_in_holds_the_first_message_for_the_chooser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no account the server cannot launch: the chat waits for its first send, and applying the intake hands
    the root the message to launch it with once an account is chosen."""
    manager, test_client = _signed_out_app(tmp_path, monkeypatch)

    response = test_client.post("/api/chats/intake", json={"message": "Teach me", "target": "new_chat"})

    assert response.status_code == 200
    path = response.get_json()["path"]
    token = _token_of(path)
    chat_id = _chat_id_of(path)
    provisional = manager.get_provisional_chat(chat_id)
    assert provisional is not None and provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    assert provisional.account_id == ""
    applied = test_client.post(f"/api/chats/intakes/{token}/apply", json={})
    assert applied.get_json() == {
        "path": f"/?chat={chat_id}",
        "chat_id": chat_id,
        "composer_text": None,
        "first_message": "Teach me",
        "hint": None,
    }


def test_intake_new_chat_naming_an_unknown_account_is_refused(client: FlaskClient) -> None:
    response = _intake(client, message="hi", target="new_chat", account_id="acct-nobody")
    assert response.status_code == 400


def test_intake_with_an_empty_message_answers_the_chat_and_sends_nothing(
    app: Flask, client: FlaskClient, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No text is nothing to send, draft, or pick a chat for: the resolved chat's path comes back alone, and with
    several chats to choose from the root's."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "first", tmp_path / "claude_config")

    sent = _intake(
        client,
        message="",
        target="chat",
        chat_id="agent-00000000000000000000000000000001",
        is_delivery_awaited=True,
    )
    drafted = _intake(client, message="", target="current_chat", is_draft=True, window_path="/")
    _track_claude_agent(app, "agent-00000000000000000000000000000002", "second", tmp_path / "claude_config")
    picked = _intake(client, message="", target="chat_selector")

    assert sent.status_code == 200
    assert sent.get_json() == {"path": "/?chat=agent-00000000000000000000000000000001"}
    assert drafted.get_json() == {"path": "/?chat=agent-00000000000000000000000000000001"}
    assert picked.get_json() == {"path": "/"}
    assert messenger.sent == []


def test_intake_to_a_chat_awaiting_its_first_send_is_held_and_applies_as_its_first_message(
    app: Flask, client: FlaskClient
) -> None:
    agent_manager: AgentManager = state_of(app).agent_manager
    awaiting = agent_manager.mint_awaiting_chat("")

    response = _intake(client, message="Begin here", target="chat", chat_id=str(awaiting.chat_id))

    assert response.status_code == 200
    token = _token_of(response.get_json()["path"])
    applied = client.post(f"/api/chats/intakes/{token}/apply", json={})
    assert applied.status_code == 200
    assert applied.get_json() == {
        "path": f"/?chat={awaiting.chat_id}",
        "chat_id": str(awaiting.chat_id),
        "composer_text": None,
        "first_message": "Begin here",
        "hint": None,
    }


def test_a_launcher_text_sent_as_the_first_run_provider_page_is_left_reaches_the_main_chats_agent(
    tmp_path: Path, signed_in_account: str
) -> None:
    """Leaving the provider page starts the main chat's agent, so the launcher's Enter pressed right after finds
    the chat being created: the text is kept for that agent and delivered as it lands, never handed to the root as
    a draft. It is the first send the agent takes, so it carries the welcome the chat opened on."""
    mngr_binary, _argv_log, gate = write_gated_mngr_binary(tmp_path)
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=messenger, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats"
    )
    # The launch's create runs in the primary agent's work dir, which the isolation fixture only names.
    Path(os.environ["MNGR_AGENT_WORK_DIR"]).mkdir(parents=True, exist_ok=True)
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    try:
        chat_id = _first_run_chat_id(manager)
        assert client.post("/api/first-run/provider-step/done").status_code == 200

        response = _intake(client, message="Write hello.py", target="main_chat", client_id="c1", desktop_id="d1")

        assert response.status_code == 200
        assert response.get_json() == {"path": f"/?chat={chat_id}"}
        creating = manager.get_provisional_chat(chat_id)
        assert creating is not None and creating.phase is ProvisionalChatPhase.CREATING
        assert [held.text for held in creating.held_sends] == ["Write hello.py"]
        gate.touch()
        wait_until_true(lambda: len(messenger.sent) == 1, 10, "the delivery of the text kept for the agent")
        ((_agent_id, delivered),) = messenger.sent
        assert delivered.startswith(f"<{SEED_CONTEXT_TAG}>")
        assert FIRST_RUN_WELCOME[0].text in delivered
        assert delivered.endswith(f"</{SEED_CONTEXT_TAG}>\nWrite hello.py")
    finally:
        # Ends the create the gate still holds when an assertion fails ahead of it.
        manager.stop()


def test_intake_held_for_a_chat_awaiting_its_first_send_is_kept_for_the_agent_a_launch_began_before_the_apply(
    app: Flask, client: FlaskClient
) -> None:
    """A text the root has yet to apply when something else launches the chat (the sign-in that gives it a
    provider) is kept for that agent: the chat no longer awaits a first message to be launched with."""
    agent_manager: AgentManager = state_of(app).agent_manager
    chat_id = agent_manager.mint_awaiting_chat("").chat_id
    token = _token_of(_intake(client, message="Begin here", target="chat", chat_id=str(chat_id)).get_json()["path"])
    with agent_manager._lock:
        agent_manager._provisional_chats[chat_id] = agent_manager._provisional_chats[chat_id].model_copy_update(
            to_update(agent_manager._provisional_chats[chat_id].field_ref().phase, ProvisionalChatPhase.CREATING)
        )

    applied = client.post(f"/api/chats/intakes/{token}/apply", json={})

    assert applied.status_code == 200
    assert applied.get_json() == {
        "path": f"/?chat={chat_id}",
        "chat_id": str(chat_id),
        "composer_text": None,
        "first_message": None,
        "hint": None,
    }
    creating = agent_manager.get_provisional_chat(str(chat_id))
    assert creating is not None
    assert [held.text for held in creating.held_sends] == ["Begin here"]


def test_only_a_text_sent_to_a_chat_being_created_is_kept_for_its_agent() -> None:
    """A draft is never sent, and a chat whose create failed has no agent on its way: both are held for the root,
    which puts the text in the composer."""
    creating_id = ChatId(f"agent-{uuid4().hex}")
    failed_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(creating_id)
    seed_failed_chat(manager, failed_id, "Chat 2")

    drafted = _intake(client, message="Draw me a seal", target="chat", chat_id=str(creating_id), is_draft=True)
    sent_to_failed = _intake(client, message="Begin here", target="chat", chat_id=str(failed_id))

    applied_draft = client.post(f"/api/chats/intakes/{_token_of(drafted.get_json()['path'])}/apply", json={})
    applied_to_failed = client.post(
        f"/api/chats/intakes/{_token_of(sent_to_failed.get_json()['path'])}/apply", json={}
    )
    assert applied_draft.get_json()["composer_text"] == "Draw me a seal"
    assert applied_to_failed.get_json()["composer_text"] == "Begin here"
    for chat_id in (creating_id, failed_id):
        provisional = manager.get_provisional_chat(chat_id)
        assert provisional is not None and provisional.held_sends == ()


def test_intake_apply_for_a_chat_destroyed_meanwhile_is_not_found(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_manager: AgentManager = state_of(app).agent_manager
    _track_claude_agent(app, "agent-00000000000000000000000000000001", "first", tmp_path / "claude_config")
    held = _intake(
        client, message="Draft", target="chat", chat_id="agent-00000000000000000000000000000001", is_draft=True
    )
    token = _token_of(held.get_json()["path"])

    agent_manager.remove_agent("agent-00000000000000000000000000000001")

    assert client.post(f"/api/chats/intakes/{token}/apply", json={}).status_code == 404
    assert client.get(f"/api/chats/intakes/{token}").status_code == 404


def _client_with_a_tracked_chat(
    messenger: RecordingMngrMessenger, agent_id: str, *, is_agent_list_known: bool = True
) -> FlaskClient:
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    if is_agent_list_known:
        manager.note_agent_list_known()
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id, name="Chat-9", state="RUNNING", labels={}, work_dir=None
        )
    return create_application(build_test_state(agent_manager=manager)).test_client()


def test_a_refused_send_with_no_reason_keeps_mngrs_words_as_details_for_the_page_to_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_id = "agent-00000000000000000000000000000741"
    messenger = RecordingMngrMessenger(
        succeeds=False, failure_reason="The send reached no agent, and mngr gave no reason.", failure_kind="unknown"
    )
    client = _client_with_a_tracked_chat(messenger, agent_id)

    response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"})

    assert response.status_code == 500
    assert response.get_json() == {"detail": "The send reached no agent, and mngr gave no reason.", "kind": "unknown"}


@pytest.mark.parametrize(
    ("kind", "sentence", "is_routine"),
    [
        ("input_blocked", "The agent is waiting on something in its terminal. Answer it there.", True),
        ("agent_unreachable", "The agent isn't running and didn't start.", False),
        ("not_ready", "The agent isn't ready for messages yet.", True),
        ("state_unknown", "Couldn't reach the agent just now.", False),
        ("agent_not_found", "Couldn't find the agent.", False),
        ("not_submitted", "The agent didn't take your message.", False),
    ],
)
def test_a_send_mngr_refused_says_what_its_kind_means_with_mngrs_words_as_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, sentence: str, is_routine: bool
) -> None:
    """An agent waiting on its terminal or still starting is the chat working as it should; any other refusal owes
    the person help, so it carries no ``routine``."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_id = "agent-00000000000000000000000000000742"
    messenger = RecordingMngrMessenger(succeeds=False, failure_reason="mngr's own words", failure_kind=kind)
    client = _client_with_a_tracked_chat(messenger, agent_id)

    body = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"}).get_json()

    routine_flag = {"routine": True} if is_routine else {}
    assert body == {"detail": "mngr's own words", "user_facing_message": sentence, "kind": kind} | routine_flag


def test_an_unconfirmed_send_leaves_the_wording_to_the_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The page words an unconfirmed send itself, with its own title and Send again; mngr's diagnostics are details."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_id = "agent-00000000000000000000000000000747"
    messenger = RecordingMngrMessenger(
        succeeds=False, failure_reason="pane content: hello", failure_kind="submission_unconfirmed"
    )
    client = _client_with_a_tracked_chat(messenger, agent_id)

    body = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"}).get_json()

    assert body == {"detail": "pane content: hello", "kind": "submission_unconfirmed"}


def test_a_send_repeated_while_the_first_is_still_on_its_way_is_unconfirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first send may still deliver the message, so the page must not offer a restart or a plain retry."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_id = "agent-00000000000000000000000000000748"
    client = _client_with_a_tracked_chat(RecordingMngrMessenger(), agent_id)

    with patch.object(SendLedger, "send_once", side_effect=SendStillUnderWayError("still on its way")):
        response = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello", "message_id": "m-1"})

    assert response.status_code == 503
    assert response.get_json() == {"detail": "The message is still on its way.", "kind": "submission_unconfirmed"}


def test_a_send_to_a_chat_that_is_gone_says_so_and_names_the_case() -> None:
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger())
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    chat_id = "agent-00000000000000000000000000000743"

    response = client.post(f"/api/chats/{chat_id}/message", json={"message": "hello"})

    assert response.status_code == 404
    assert response.get_json() == {
        "detail": f"Chat '{chat_id}' not found",
        "user_facing_message": (
            "This chat is no longer here. It was deleted. Your message is still in the box, so you can paste it into "
            "a new chat."
        ),
        "routine": True,
        "kind": "chat_gone",
    }


def test_before_the_agent_list_is_read_a_send_is_told_the_workspace_is_still_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_id = "agent-00000000000000000000000000000744"
    client = _client_with_a_tracked_chat(RecordingMngrMessenger(), agent_id, is_agent_list_known=False)

    body = client.post(f"/api/chats/{agent_id}/message", json={"message": "hello"}).get_json()

    assert body["kind"] == "chat_starting"
    assert body["user_facing_message"] == "This workspace is still starting up."
    assert body["routine"] is True


def _failing_agent_listing() -> list[AgentInfo]:
    """An agent listing that fails, as ``mngr list`` does when it cannot list."""
    raise MngrError("mngr list failed")


def test_a_failed_first_listing_with_no_observer_is_told_apart_from_the_start_up_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), agent_lister=_failing_agent_listing
    )
    manager.start_without_observe()
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    response = client.post("/api/chats/agent-00000000000000000000000000000745/message", json={"message": "hello"})

    assert response.status_code == 503
    assert response.get_json()["kind"] == "agent_list_unreadable"
    assert response.get_json()["user_facing_message"] == "Chat couldn't load this workspace's chats."
    assert "routine" not in response.get_json()


def test_an_intake_before_the_agent_list_is_read_says_chat_is_still_starting_and_to_send_it_again_soon() -> None:
    """The sentence leaves when to send it again to ``retry_advice``, so a caller whose own Try again is beside it
    does not say it twice."""
    manager = AgentManager.build(WebSocketBroadcaster())
    test_client = create_application(build_test_state(agent_manager=manager)).test_client()

    response = test_client.post("/api/chats/intake", json={"message": "hi", "target": "new_chat"})

    assert response.status_code == 503
    assert response.get_json() == {
        "detail": "The chat app has not read its agent list from mngr yet; try again shortly.",
        "user_facing_message": "Chat is still starting in this workspace.",
        "routine": True,
        "kind": "chat_starting",
        "retry_advice": "soon",
    }


def test_an_intake_whose_agent_list_cannot_be_read_advises_no_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), agent_lister=_failing_agent_listing
    )
    manager.start_without_observe()
    test_client = create_application(build_test_state(agent_manager=manager)).test_client()

    response = test_client.post("/api/chats/intake", json={"message": "hi", "target": "new_chat"})

    assert response.status_code == 503
    assert response.get_json()["kind"] == "agent_list_unreadable"
    assert "retry_advice" not in response.get_json()


def test_an_intake_its_chat_would_not_take_advises_sending_it_again_now(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    agent_id = "agent-00000000000000000000000000000750"
    messenger = RecordingMngrMessenger(succeeds=False, failure_reason="mngr's own words", failure_kind="not_submitted")
    client = _client_with_a_tracked_chat(messenger, agent_id)

    response = _intake(client, message="hi", target="chat", chat_id=agent_id, is_delivery_awaited=True)

    assert response.status_code == 500
    assert response.get_json() == {
        "detail": "mngr's own words",
        "user_facing_message": "Chat couldn't take this.",
        "kind": "not_submitted",
        "retry_advice": "now",
    }


def test_an_intake_for_a_chat_that_is_gone_asks_for_another_chat(client: FlaskClient) -> None:
    response = _intake(client, message="hi", target="chat", chat_id="agent-nobody")

    assert response.status_code == 404
    assert response.get_json()["user_facing_message"] == (
        "That chat is no longer here. Pick another chat, or start a new one."
    )


def test_an_intake_sent_to_a_chat_whose_account_was_signed_out_says_so_rather_than_asking_for_a_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id = "agent-00000000000000000000000000000749"
    client, messenger = _client_with_account_labeled_chat(tmp_path, monkeypatch, agent_id, "signed-out-account-8813")

    response = _intake(client, message="hi", target="chat", chat_id=agent_id, is_delivery_awaited=True)

    assert response.status_code == 409
    body = response.get_json()
    assert body["kind"] == "account_signed_out"
    assert body["user_facing_message"] == (
        "You signed out of the account this chat runs on. Choose a provider to continue it on."
    )
    assert body["routine"] is True
    assert "retry_advice" not in body
    assert messenger.sent == []


def test_an_unexpected_exception_keeps_the_exception_as_detail_and_leaves_the_wording_to_the_page(
    client: FlaskClient,
) -> None:
    with patch("imbue.chat.server._find_active_agent", side_effect=RuntimeError("boom in the route")):
        response = client.post("/api/chats/agent-00000000000000000000000000000746/start", json={})

    assert response.status_code == 500
    # No sentence of its own: each page names what failed, and the reader says it owes help.
    assert response.get_json() == {"detail": "Internal server error: boom in the route"}


def test_a_refused_create_says_what_to_do_for_its_cause(
    client: FlaskClient, app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-123")
    _register_agent(app, "agent-123", "primary", "RUNNING")

    unusable_name = client.post("/api/chats/create", json={"name": "!!!"})
    gone_account = client.post("/api/chats/create", json={"account_id": "acct-removed-earlier"})
    relaunch_renamed = client.post(
        "/api/chats/create", json={"chat_id": "agent-00000000000000000000000000000747", "name": "Renamed"}
    )

    assert unusable_name.status_code == 400
    assert unusable_name.get_json()["user_facing_message"] == "Pick a name with at least one letter or number."
    assert unusable_name.get_json()["routine"] is True
    assert "no usable characters" in unusable_name.get_json()["detail"]
    assert gone_account.get_json()["user_facing_message"] == (
        "The account this chat was going to start on was signed out. Choose a provider to start it on."
    )
    assert gone_account.get_json()["kind"] == "account_signed_out"
    assert relaunch_renamed.status_code == 400
    assert relaunch_renamed.get_json()["user_facing_message"] == "This chat couldn't be started."
    assert "routine" not in relaunch_renamed.get_json()
    assert "a launch cannot rename" in relaunch_renamed.get_json()["detail"]


def test_a_delete_that_removed_the_agents_but_not_the_folder_says_the_chat_may_come_back(client: FlaskClient) -> None:
    chat_id = "agent-00000000000000000000000000000748"
    agent_info = _agent_info(agent_id=chat_id, name="half-gone")
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(
            AgentManager,
            "destroy_chat",
            side_effect=ChatPartlyDestroyedError("Destroyed the agents of chat, but its folder could not be removed"),
        ),
    ):
        response = client.post(f"/api/chats/{chat_id}/destroy")

    assert response.status_code == 500
    assert response.get_json()["kind"] == "partly_deleted"
    assert "If the chat comes back later, delete it again." in response.get_json()["user_facing_message"]
    assert "routine" not in response.get_json()


def test_a_tap_refused_while_a_permission_request_waits_says_to_answer_it(client: FlaskClient, tmp_path: Path) -> None:
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    (state_dir / PERMISSIONS_WAITING_MARKER_FILENAME).write_text("")
    agent_info = _agent_info(agent_state_dir=state_dir, claude_config_dir=config_dir)
    watcher = _FakeClaudeTapWatcher([[{"queued_id": "q1", "content": "hi"}]])
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=watcher),
    ):
        response = client.post("/api/chats/agent-123/shoulder-tap-atomic")

    assert response.status_code == 409
    assert response.get_json()["kind"] == "permissions_waiting"
    assert response.get_json()["user_facing_message"] == (
        "This chat is waiting on a permission request. Answer it first."
    )
    assert response.get_json()["routine"] is True


def test_deleting_a_chat_whose_create_failed_drops_it(app: Flask) -> None:
    manager = state_of(app).agent_manager
    manager.note_agent_list_known()
    seed_failed_chat(manager, ChatId("failed-1"), "Chat 1")
    client = app.test_client()

    response = client.post("/api/chats/failed-1/destroy")

    assert response.status_code == 200
    assert manager.get_provisional_chat("failed-1") is None
    assert client.post("/api/chats/failed-1/destroy").status_code == 404


def _manager_with_known_agents() -> tuple[AgentManager, RecordingMngrMessenger]:
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    return manager, messenger


@pytest.mark.parametrize(
    ("harness", "message", "is_compaction_shown"),
    [
        pytest.param(HarnessType.CLAUDE, "/compact", True, id="claude_bare"),
        pytest.param(HarnessType.CLAUDE, "/compact keep the test plan", True, id="claude_with_instructions"),
        pytest.param(HarnessType.CLAUDE, "please compact", False, id="claude_prose"),
    ],
)
def test_a_compact_command_sent_from_the_composer_shows_the_compaction_it_starts(
    tmp_path: Path, harness: HarnessType, message: str, is_compaction_shown: bool
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    # The fixture's transcript holds one exchange, the least Claude Code compacts.
    claude_agent_info, _ = make_agent_fixture(tmp_path, agent_id=agent_id)
    agent_info = claude_agent_info.model_copy_update(to_update(claude_agent_info.field_ref().harness, harness))
    manager, messenger = _manager_with_known_agents()
    state = build_test_state(agent_manager=manager)
    try:
        with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
            response = (
                create_application(state)
                .test_client()
                .post(f"/api/chats/{agent_id}/message", json={"message": message})
            )

        assert response.status_code == 200
        assert messenger.sent == [(agent_id, message)]
        if is_compaction_shown:
            assert manager._compaction_pending_by_agent[agent_id][1] == CompactionCause.MANUAL
        else:
            assert agent_id not in manager._compaction_pending_by_agent
    finally:
        state.shutdown()


@pytest.mark.parametrize(
    "session_events",
    [
        pytest.param([], id="fresh_chat"),
        pytest.param([_user_event("uuid-1", "2026-01-01T00:00:00Z", "Hello agent!")], id="no_reply_yet"),
    ],
)
def test_a_compact_command_before_the_first_reply_is_declined_and_not_sent(
    tmp_path: Path, session_events: list[dict[str, Any]]
) -> None:
    agent_info, _ = make_agent_fixture(tmp_path, agent_id=f"agent-{uuid4().hex}", session_events=session_events)
    manager, messenger = _manager_with_known_agents()
    state = build_test_state(agent_manager=manager)
    try:
        with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
            response = (
                create_application(state)
                .test_client()
                .post(f"/api/chats/{agent_info.id}/message", json={"message": "/compact"})
            )

        assert response.status_code == 409
        assert response.get_json() == {
            "detail": "Nothing to compact yet.",
            "user_facing_message": "Nothing to compact yet.",
            "routine": True,
            "kind": "nothing_to_compact",
        }
        assert messenger.sent == []
        assert agent_info.id not in manager._compaction_pending_by_agent
    finally:
        state.shutdown()


# Older than the compaction status timeout: a marker or request this old is no compaction in flight.
_STALE_COMPACTION_SECONDS = PENDING_COMPACTION_TIMEOUT_SECONDS + 60.0


def test_the_stop_button_clears_a_compaction_it_cancelled(tmp_path: Path) -> None:
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    agent_id = f"agent-{uuid4().hex}"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    marker = write_compacting_marker(state_dir, "manual")
    manager, _ = _manager_with_known_agents()
    manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())
    app = create_application(build_test_state(agent_manager=manager))
    fake_watcher = _fake_claude_interrupt_watcher(block="queued behind it", queued=[{"queued_id": "q1"}])
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()),
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == "queued behind it"
    assert not marker.exists()
    assert agent_id not in manager._compaction_pending_by_agent


@pytest.mark.parametrize("body", [None, {"keep_queue": True}])
def test_an_interrupt_clears_a_compaction_its_restart_ended(tmp_path: Path, body: dict[str, bool] | None) -> None:
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    agent_id = f"agent-{uuid4().hex}"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir, claude_config_dir=config_dir)
    marker = write_compacting_marker(state_dir, "manual")
    manager, _ = _manager_with_known_agents()
    manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())
    app = create_application(build_test_state(agent_manager=manager))
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=_fake_queue_watcher("")),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()),
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/interrupt", json=body)

    assert response.status_code == 200
    assert not marker.exists()
    assert agent_id not in manager._compaction_pending_by_agent


def test_a_compact_command_the_agent_refused_shows_no_compaction(tmp_path: Path) -> None:
    agent_id = f"agent-{uuid4().hex}"
    agent_info, _ = make_agent_fixture(tmp_path, agent_id=agent_id)
    messenger = RecordingMngrMessenger(succeeds=False)
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    state = build_test_state(agent_manager=manager)
    try:
        with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
            response = (
                create_application(state)
                .test_client()
                .post(f"/api/chats/{agent_id}/message", json={"message": "/compact"})
            )

        assert response.status_code == 500
        assert response.get_json()["kind"] == messenger.failure_kind
        assert messenger.sent == [(agent_id, "/compact")]
        assert agent_id not in manager._compaction_pending_by_agent
    finally:
        state.shutdown()


_EXCHANGE_EVENTS: Final[list[dict[str, Any]]] = [
    {"type": "user_message", "event_id": "evt-user", "content": "Hello agent!"},
    {"type": "assistant_message", "event_id": "evt-reply", "text": "Hello! How can I help you?", "tool_calls": []},
]
_COMPACTED_EVENT: Final[dict[str, Any]] = {
    "type": "user_message",
    "event_id": "evt-compacted",
    "role": "system",
    "content": "Context was compacted",
    "display": DisplayKind.STATUS.value,
    "non_turn_tail": True,
}

_COMPACTING_THROUGH_MNGR_HARNESSES: Final[tuple[HarnessType, ...]] = (HarnessType.CODEX, HarnessType.PI_CODING)


@contextmanager
def _compact_sent_from_the_composer(
    tmp_path: Path,
    harness: HarnessType,
    message: str = "/compact",
    events: list[dict[str, Any]] = _EXCHANGE_EVENTS,
    messenger: RecordingMngrMessenger | None = None,
    lifecycle_state: str = "RUNNING",
    activity_state: ActivityState | None = None,
) -> Generator[tuple[TestResponse, AgentManager, RecordingMngrMessenger, str], None, None]:
    """Send ``message`` from the composer of a ``harness`` chat whose transcript holds ``events``; the app stays up
    until the block ends."""
    agent_id = f"agent-{uuid4().hex}"
    running_agent_info = _agent_info(agent_id=agent_id, harness=harness, agent_state_dir=tmp_path / "state")
    agent_info = running_agent_info.model_copy_update(to_update(running_agent_info.field_ref().state, lifecycle_state))
    recording_messenger = messenger if messenger is not None else RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=recording_messenger)
    manager.note_agent_list_known()
    if activity_state is not None:
        seed_agent_state(manager, agent_id, name=agent_info.name, harness=harness, activity_state=activity_state)
    state = build_test_state(agent_manager=manager)
    try:
        with (
            patch("imbue.chat.server._find_active_agent", return_value=agent_info),
            patch.object(
                ChatAppState, "get_or_create_watcher", return_value=SimpleNamespace(get_all_events=lambda: events)
            ),
        ):
            response = (
                create_application(state)
                .test_client()
                .post(f"/api/chats/{agent_id}/message", json={"message": message})
            )
        yield response, manager, recording_messenger, agent_id
    finally:
        state.shutdown()


@pytest.mark.parametrize("harness", _COMPACTING_THROUGH_MNGR_HARNESSES)
@pytest.mark.parametrize(
    ("message", "instructions"),
    [
        pytest.param("/compact", None, id="bare"),
        pytest.param("/compact keep the test plan", "keep the test plan", id="with_instructions"),
    ],
)
def test_a_compact_command_from_a_codex_or_pi_composer_asks_mngr_to_compact_instead_of_sending_it(
    tmp_path: Path, harness: HarnessType, message: str, instructions: str | None
) -> None:
    with _compact_sent_from_the_composer(tmp_path, harness, message) as (response, manager, messenger, agent_id):
        assert response.status_code == 200
        assert response.get_json() == {"status": "compaction_requested"}
        assert messenger.compactions == [(agent_id, instructions)]
        assert messenger.sent == []
        # No session was built, so nothing reached the harness's own send path either.
        assert agent_id not in manager._session_by_agent
        assert manager._compaction_pending_by_agent[agent_id][1] == CompactionCause.MANUAL


@pytest.mark.parametrize("harness", _COMPACTING_THROUGH_MNGR_HARNESSES)
@pytest.mark.parametrize(
    "events",
    [
        pytest.param([], id="fresh_chat"),
        pytest.param(_EXCHANGE_EVENTS[:1], id="no_reply_yet"),
        pytest.param([*_EXCHANGE_EVENTS, _COMPACTED_EVENT], id="nothing_said_since_the_last_compaction"),
    ],
)
def test_a_compact_command_with_nothing_to_compact_is_declined_without_asking_mngr(
    tmp_path: Path, harness: HarnessType, events: list[dict[str, Any]]
) -> None:
    with _compact_sent_from_the_composer(tmp_path, harness, events=events) as (response, manager, messenger, agent_id):
        assert response.status_code == 409
        assert response.get_json() == {
            "detail": "Nothing to compact yet.",
            "user_facing_message": "Nothing to compact yet.",
            "routine": True,
            "kind": "nothing_to_compact",
        }
        assert messenger.compactions == []
        assert agent_id not in manager._compaction_pending_by_agent


def test_a_compact_command_after_a_new_exchange_since_the_last_compaction_asks_mngr(tmp_path: Path) -> None:
    events = [*_EXCHANGE_EVENTS, _COMPACTED_EVENT, *_EXCHANGE_EVENTS]
    with _compact_sent_from_the_composer(tmp_path, HarnessType.CODEX, events=events) as (
        response,
        _,
        messenger,
        agent_id,
    ):
        assert response.status_code == 200
        assert messenger.compactions == [(agent_id, None)]


@pytest.mark.parametrize("harness", _COMPACTING_THROUGH_MNGR_HARNESSES)
@pytest.mark.parametrize(
    ("lifecycle_state", "activity_state", "detail"),
    [
        pytest.param("RUNNING", ActivityState.THINKING, COMPACT_WHILE_BUSY_DETAIL, id="mid_turn"),
        pytest.param("RUNNING", ActivityState.COMPACTING, COMPACT_WHILE_BUSY_DETAIL, id="already_compacting"),
        pytest.param("STOPPED", None, COMPACT_WHILE_STOPPED_DETAIL, id="stopped"),
    ],
)
def test_a_compact_command_while_the_agent_cannot_compact_is_declined_without_asking_mngr(
    tmp_path: Path, harness: HarnessType, lifecycle_state: str, activity_state: ActivityState | None, detail: str
) -> None:
    """mngr's compaction would abort a running turn (Codex and Pi both start it in the turn's place)."""
    with _compact_sent_from_the_composer(
        tmp_path, harness, lifecycle_state=lifecycle_state, activity_state=activity_state
    ) as (response, manager, messenger, agent_id):
        assert response.status_code == 409
        assert response.get_json() == {
            "detail": detail,
            "user_facing_message": detail,
            "routine": True,
            "kind": COMPACT_UNAVAILABLE_SEND_FAILURE_KIND,
        }
        assert messenger.compactions == []
        assert agent_id not in manager._compaction_pending_by_agent


@pytest.mark.parametrize(
    ("failure", "status_code"),
    [
        pytest.param(
            SendFailure(reason=COMPACT_WHILE_BUSY_DETAIL, kind=COMPACT_UNAVAILABLE_SEND_FAILURE_KIND),
            409,
            id="mngr_sees_a_turn_running",
        ),
        pytest.param(
            SendFailure(reason="failed to request context compaction: the daemon hung up", kind="unknown"),
            500,
            id="the_request_failed",
        ),
    ],
)
def test_a_compaction_mngr_did_not_start_leaves_no_compaction_showing(
    tmp_path: Path, failure: SendFailure, status_code: int
) -> None:
    messenger = RecordingMngrMessenger(compaction_failure=failure)
    with _compact_sent_from_the_composer(tmp_path, HarnessType.CODEX, messenger=messenger) as (
        response,
        manager,
        _,
        agent_id,
    ):
        assert response.status_code == status_code
        body = response.get_json()
        assert (body["detail"], body["kind"]) == (failure.reason, failure.kind)
        if status_code == 409:
            assert body["user_facing_message"] == failure.reason
        assert messenger.compactions == [(agent_id, None)]
        assert agent_id not in manager._compaction_pending_by_agent


def _claude_stop_with_no_open_turn(tmp_path: Path) -> tuple[AgentInfo, Path]:
    """A claude agent with an active chord binding and no turn in flight."""
    state_dir, config_dir = _claude_tap_dirs(tmp_path)
    (state_dir / "active").unlink()
    agent_info = _agent_info(agent_id=f"agent-{uuid4().hex}", agent_state_dir=state_dir, claude_config_dir=config_dir)
    return agent_info, state_dir


def test_the_stop_button_cancels_a_compaction_with_no_turn_in_flight_and_clears_it(tmp_path: Path) -> None:
    agent_info, state_dir = _claude_stop_with_no_open_turn(tmp_path)
    marker = write_compacting_marker(state_dir, "manual")
    manager, messenger = _manager_with_known_agents()
    manager.note_compaction_requested(agent_info.id, CompactionCause.IDLE, time.monotonic())
    app = create_application(build_test_state(agent_manager=manager))
    fake_watcher = _fake_claude_interrupt_watcher(block="", queued=[])
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = app.test_client().post(f"/api/chats/{agent_info.id}/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == ""
    assert messenger.pressed == [(agent_info.id, "M-q")]
    mock_run.assert_not_called()
    assert not marker.exists()
    assert agent_info.id not in manager._compaction_pending_by_agent


def test_the_stop_button_with_no_turn_and_no_compaction_interrupts_and_clears_nothing(tmp_path: Path) -> None:
    agent_info, state_dir = _claude_stop_with_no_open_turn(tmp_path)
    # A marker past the stale timeout is not a compaction in flight, and the stop leaves it be.
    stale_marker = write_compacting_marker(state_dir, "manual", started_seconds_ago=_STALE_COMPACTION_SECONDS)
    manager, messenger = _manager_with_known_agents()
    app = create_application(build_test_state(agent_manager=manager))
    fake_watcher = _fake_claude_interrupt_watcher(block="", queued=[])
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(ChatAppState, "get_or_create_watcher", return_value=fake_watcher),
        patch("imbue.chat.server.run_local_command_modern_version") as mock_run,
    ):
        response = app.test_client().post(f"/api/chats/{agent_info.id}/drain-to-composer")

    assert response.status_code == 200
    assert response.get_json()["block"] == ""
    assert messenger.pressed == []
    mock_run.assert_not_called()
    assert stale_marker.exists()


def test_the_interrupt_route_clears_a_compaction_its_restart_ended(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    marker = write_compacting_marker(state_dir, "auto")
    agent_id = f"agent-{uuid4().hex}"
    agent_info = _agent_info(agent_id=agent_id, agent_state_dir=state_dir)
    manager, _ = _manager_with_known_agents()
    manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())
    app = create_application(build_test_state(agent_manager=manager))
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()),
    ):
        response = app.test_client().post(f"/api/chats/{agent_id}/interrupt")

    assert response.status_code == 200
    assert not marker.exists()
    assert agent_id not in manager._compaction_pending_by_agent


def test_a_live_compacted_event_reaches_the_stream_and_later_reads_with_its_cause(tmp_path: Path) -> None:
    agent_info, session_file = make_agent_fixture(tmp_path, agent_id=f"agent-{uuid4().hex}")
    manager, _ = _manager_with_known_agents()
    state = build_test_state(agent_manager=manager)
    watcher = state.get_or_create_watcher(agent_info)
    stream = state.event_queues.register(agent_info.id)
    manager.note_compaction_requested(agent_info.id, CompactionCause.IDLE, time.monotonic() - 5.0)
    try:
        with session_file.open("a") as handle:
            handle.write(json.dumps(compact_summary_record(f"uuid-{uuid4().hex}", utc_iso_seconds_ago())) + "\n")

        streamed = stream.get(timeout=10.0)
        assert streamed is not None
        assert streamed["content"] == "Context was compacted"
        assert streamed["compaction_cause"] == "idle"
        stored = [event for event in watcher.get_all_events() if event.get("content") == "Context was compacted"]
        assert [event["compaction_cause"] for event in stored] == ["idle"]
        assert agent_info.id not in manager._compaction_pending_by_agent
    finally:
        state.shutdown()


def test_a_compaction_that_finished_while_no_watcher_ran_ends_when_the_chat_is_opened(tmp_path: Path) -> None:
    events = [compact_summary_record("uuid-compacted-while-closed", utc_iso_seconds_ago())]
    agent_info, _ = make_agent_fixture(tmp_path, agent_id=f"agent-{uuid4().hex}", session_events=events)
    manager, _ = _manager_with_known_agents()
    manager.note_compaction_requested(agent_info.id, CompactionCause.IDLE, time.monotonic() - 30.0)
    state = build_test_state(agent_manager=manager)
    try:
        watcher = state.get_or_create_watcher(agent_info)

        assert [event.get("compaction_cause") for event in watcher.get_all_events()] == ["idle"]
        assert agent_info.id not in manager._compaction_pending_by_agent
    finally:
        state.shutdown()


def test_the_chat_describes_its_api_the_way_its_manifest_says(client: FlaskClient) -> None:
    assert_api_schema_describes_app(client, Path(__file__).resolve().parents[2] / "app.toml")


def test_the_path_the_manifest_names_reads_and_changes_the_suggestion_switches_as_the_shell_asks(
    client: FlaskClient,
) -> None:
    """The shell's workspace routes pass a client's read and write to the manifest's ``suggestion_settings_path``,
    and read both switches out of ``settings`` in what comes back."""
    path = load_manifest(Path(__file__).resolve().parents[2] / "app.toml").suggestion_settings_path
    assert path is not None

    read = client.get(path)
    changed = client.put(path, json={"is_next_step_suggestions_enabled": False})

    assert (read.status_code, changed.status_code) == (200, 200)
    switches = ("is_next_step_suggestions_enabled", "is_new_chat_suggestions_enabled")
    assert [read.get_json()["settings"][switch] for switch in switches] == [True, True]
    assert [changed.get_json()["settings"][switch] for switch in switches] == [False, True]
    assert client.get(path).get_json() == changed.get_json()


def test_the_path_the_manifest_names_says_whether_the_first_runs_provider_page_is_owed_as_the_shell_asks(
    tmp_path: Path,
) -> None:
    """The shell asks the manifest's ``first_run_provider_step_path`` as it serves its own page, and reads
    ``is_pending`` out of what comes back."""
    path = load_manifest(Path(__file__).resolve().parents[2] / "app.toml").first_run_provider_step_path
    assert path is not None
    agent_manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path)
    agent_manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=agent_manager)).test_client()

    before = client.get(path)
    _first_run_chat_id(agent_manager)
    owed = client.get(path)

    assert (before.status_code, before.get_json()) == (200, {"is_pending": False})
    assert (owed.status_code, owed.get_json()) == (200, {"is_pending": True})


def test_the_path_the_manifest_names_reads_and_changes_the_cloud_connections_setting_as_the_shell_asks(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shell's workspace routes pass the owner's read and write to the manifest's ``cloud_connections_path``,
    and read ``is_enabled`` out of what comes back."""
    path = load_manifest(Path(__file__).resolve().parents[2] / "app.toml").cloud_connections_path
    assert path is not None
    host_dir = tmp_path / "host"
    host_dir.mkdir()
    (host_dir / "env").write_text("ENABLE_CLAUDEAI_MCP_SERVERS=false\n")
    monkeypatch.setenv("MNGR_HOST_DIR", str(host_dir))

    read = client.get(path)
    changed = client.put(path, json={"is_enabled": True})

    assert (read.status_code, changed.status_code) == (200, 200)
    assert read.get_json() == {"is_enabled": False}
    assert changed.get_json() == {"is_enabled": True}
    assert client.get(path).get_json() == changed.get_json()


def test_the_path_the_manifest_names_takes_a_message_for_a_chat_as_the_shell_passes_one() -> None:
    """The shell's workspace route passes the owner's message to the manifest's ``chat_message_path``, with the
    chat's id in place of the placeholder and the two fields a client sent."""
    path = load_manifest(Path(__file__).resolve().parents[2] / "app.toml").chat_message_path
    assert path is not None
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)

    response = client.post(
        path.for_chat(chat_id),
        json={"message": "You may use GitHub now.", "message_id": "permission-req-77-granted"},
    )

    assert (response.status_code, response.get_json()) == (202, {"status": "held", "phase": None})
    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None
    assert [(held.message_id, held.text) for held in proto.held_sends] == [
        ("permission-req-77-granted", "You may use GitHub now.")
    ]


def _identity_header(identity: RequestIdentity) -> dict[str, str]:
    return {IDENTITY_HEADER: identity.model_dump_json(exclude_none=True)}


_VISITOR = RequestIdentity(owner=False, user_id="user-bob-4471", email="bob@example.com")
_VISITOR_KEY = "user:user-bob-4471"
_VISITING_AGENT = RequestIdentity(
    owner=False, agent_id="va-0123456789abcdef0123456789abcdef", agent_name="Josh's Claude", granter="user:8c0f"
)
_BRACKETED_AGENT = RequestIdentity(
    owner=False, agent_id="va-0123456789abcdef0123456789abcdef", agent_name="Josh's [Claude]", granter="user:8c0f"
)
_OWNER_ACCOUNT = RequestIdentity(owner=True, user_id="user-owner-9c21", email="owner@example.com")


def test_a_visitors_message_reaches_the_agent_prefixed_and_is_annotated(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    agent_id = "agent-00000000000000000000000000000031"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-31")
    client = app.test_client()

    response = client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": "please rebase", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 200
    # No shell to ask for a name, so the visitor is named after their email.
    assert messenger.sent == [(agent_id, "[from: bob] please rebase")]
    (annotation,) = state_of(app).authors.annotations(ChatId(agent_id))
    assert (annotation.message_id, str(annotation.author), annotation.display_name) == (
        "m-1",
        "user:user-bob-4471",
        "bob",
    )
    assert annotation.text_sha256 == text_sha256("[from: bob] please rebase")


def test_a_visitors_intake_reaches_the_agent_prefixed_and_is_annotated(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    """The launcher's text enters through the intake route rather than the message route, and is attributed the
    same way."""
    agent_id = "agent-00000000000000000000000000000035"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-35")
    client = app.test_client()

    response = client.post(
        "/api/chats/intake",
        json={"message": "please deploy", "target": "chat", "chat_id": agent_id, "is_delivery_awaited": True},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 200
    assert messenger.sent == [(agent_id, "[from: bob] please deploy")]
    (annotation,) = state_of(app).authors.annotations(ChatId(agent_id))
    assert (str(annotation.author), annotation.display_name) == ("user:user-bob-4471", "bob")
    assert annotation.text_sha256 == text_sha256("[from: bob] please deploy")


def test_a_visitors_slash_command_is_delivered_as_typed_but_still_annotated(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    agent_id = "agent-00000000000000000000000000000032"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-32")
    client = app.test_client()

    client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": "/clear", "message_id": "m-2"},
        headers=_identity_header(_VISITING_AGENT),
    )

    assert messenger.sent == [(agent_id, "/clear")]
    (annotation,) = state_of(app).authors.annotations(ChatId(agent_id))
    assert (str(annotation.author), annotation.display_name) == (
        "agent:va-0123456789abcdef0123456789abcdef",
        "Josh's Claude",
    )


def test_a_name_the_prefix_cannot_carry_is_made_safe_before_delivery_and_annotation(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    agent_id = "agent-00000000000000000000000000000034"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-34")
    client = app.test_client()

    client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": "hello", "message_id": "m-3"},
        headers=_identity_header(_BRACKETED_AGENT),
    )

    assert messenger.sent == [(agent_id, "[from: Josh's [Claude] hello")]
    (annotation,) = state_of(app).authors.annotations(ChatId(agent_id))
    assert annotation.display_name == "Josh's [Claude"


def test_the_owners_messages_are_never_prefixed_and_only_a_pages_are_annotated(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    """A send with no identity header (a script's, the terminal's) writes no annotation, so the owner is not
    overcounted among a chat's participants; a page's send, which a proxy stamped, is annotated under the owner's
    key of the moment. Neither is ever prefixed."""
    agent_id = "agent-00000000000000000000000000000033"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-33")
    client = app.test_client()

    client.post(f"/api/chats/{agent_id}/message", json={"message": "one"})
    client.post(f"/api/chats/{agent_id}/message", json={"message": "two"}, headers=_identity_header(_OWNER_ACCOUNT))
    client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": "three"},
        headers=_identity_header(RequestIdentity(owner=True)),
    )

    assert messenger.sent == [(agent_id, "one"), (agent_id, "two"), (agent_id, "three")]
    annotations = state_of(app).authors.annotations(ChatId(agent_id))
    assert [(str(annotation.author), annotation.text_sha256) for annotation in annotations] == [
        ("user:user-owner-9c21", text_sha256("two")),
        ("owner", text_sha256("three")),
    ]


def test_the_build_app_request_reaches_the_agent_behind_the_block_that_asks_for_its_reply(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    """The checklist's request, typed or sent from outside a chat page, goes behind the block; any other words go as
    they are. A page's send is annotated with the text as delivered, which is what the transcript records."""
    agent_id = "agent-00000000000000000000000000000036"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-36")
    client = app.test_client()

    client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": BUILD_APP_REQUEST_TEXT, "message_id": "m-1"},
        headers=_identity_header(_OWNER_ACCOUNT),
    )
    client.post(f"/api/chats/{agent_id}/message", json={"message": "Can you help me build an app? A todo list."})
    client.post(
        "/api/chats/intake",
        json={"message": BUILD_APP_REQUEST_TEXT, "target": "chat", "chat_id": agent_id, "is_delivery_awaited": True},
    )

    delivered = f"{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}"
    assert messenger.sent == [
        (agent_id, delivered),
        (agent_id, "Can you help me build an app? A todo list."),
        (agent_id, delivered),
    ]
    (annotation,) = state_of(app).authors.annotations(ChatId(agent_id))
    assert (annotation.message_id, annotation.text_sha256) == ("m-1", text_sha256(delivered))


def test_a_visitors_build_app_request_reaches_the_agent_prefixed_ahead_of_the_block(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    """The page reads the words behind the prefix, so the block follows it, and the annotation that names the visitor
    hashes the whole of what was delivered."""
    agent_id = "agent-00000000000000000000000000000037"
    seed_agent_state(state_of(app).agent_manager, agent_id, name="Chat-37")
    client = app.test_client()

    client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": BUILD_APP_REQUEST_TEXT, "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )

    delivered = f"[from: bob] {BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}"
    assert messenger.sent == [(agent_id, delivered)]
    (annotation,) = state_of(app).authors.annotations(ChatId(agent_id))
    assert (str(annotation.author), annotation.text_sha256) == (_VISITOR_KEY, text_sha256(delivered))


def test_a_build_app_request_held_for_a_chat_being_created_is_listed_as_its_words() -> None:
    """The agent the chat gets is handed the block; every page is shown the request's words alone."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)

    client.post(f"/api/chats/{chat_id}/message", json={"message": BUILD_APP_REQUEST_TEXT, "message_id": "m-1"})

    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None
    assert [held.text for held in proto.held_sends] == [f"{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}"]
    (shown,) = manager.get_provisional_chats_as_shown()
    replayed = provisional_chat_created_message(shown)
    assert [{key: held[key] for key in ("text", "display", "display_body")} for held in replayed["held_sends"]] == [
        {
            "text": f"{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}",
            "display": DisplayKind.PROMPT_WITH_CONTEXT.value,
            "display_body": BUILD_APP_REQUEST_TEXT,
        }
    ]


def test_stop_hands_a_held_build_app_request_back_to_the_composer_as_its_words() -> None:
    """The agent would have been handed the block; the composer gets the words the user sent."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    _manager, client = _creating_chat_and_client(chat_id)
    client.post(f"/api/chats/{chat_id}/message", json={"message": "first", "message_id": "m-1"})
    client.post(f"/api/chats/{chat_id}/message", json={"message": BUILD_APP_REQUEST_TEXT, "message_id": "m-2"})

    response = client.post(f"/api/chats/{chat_id}/drain-to-composer")

    assert response.get_json() == {"block": f"first\n{BUILD_APP_REQUEST_TEXT}"}


@pytest.mark.parametrize("route", ["drain-to-composer", "shoulder-tap-atomic"])
def test_a_queued_build_app_request_handed_back_to_the_composer_comes_back_as_its_words(
    tmp_path: Path, route: str
) -> None:
    """Stop's interrupt and a shoulder tap whose resend failed both hand the queue back for the composer."""
    agent_id = "codex-agent-11"
    agent_info = _model_agent_info(agent_id, tmp_path, harness=HarnessType.CODEX)
    queue = f"fix the header\n{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}"
    ledger = _FakeCodexLedger(interrupt_block=queue, tap_returned_block=queue)
    client = _codex_client(agent_info)
    with (
        patch("imbue.chat.server._find_active_agent", return_value=agent_info),
        patch.object(AgentManager, "get_or_create_session", return_value=_codex_session_over(ledger)),
    ):
        response = client.post(f"/api/chats/{agent_id}/{route}")

    assert response.get_json()["block"] == f"fix the header\n{BUILD_APP_REQUEST_TEXT}"


_TEA_REMOVED_NOTE: Final[str] = (
    "<removed-memories>\n"
    'The user removed these from your memory: "Tea". '
    "Treat them as forgotten: don't act on them, even where they come up earlier in this conversation, "
    "unless the user says them again. Don't save them again unless the user asks you to, and don't mention "
    "this note.\n"
    "</removed-memories>\n"
)


def _remove_memory(app: Flask, title: str) -> None:
    """The user removes a saved memory, as the memory card or the Memory app does."""
    folder = state_of(app).memory_folder
    note = folder.create_note(note_draft(title, f"about {title}", "body"))
    folder.remove_note(note.id, note.version)


def _send_as_owner(client: FlaskClient, chat_id: str, message: str) -> Any:
    return client.post(
        f"/api/chats/{chat_id}/message",
        json={"message": message, "message_id": uuid4().hex},
        headers=_identity_header(_OWNER_ACCOUNT),
    )


def _open_chat(app: Flask, number: int) -> str:
    """A chat a person has already sent a message to."""
    chat_id = f"agent-000000000000000000000000000001{number:02d}"
    seed_agent_state(state_of(app).agent_manager, chat_id, name=f"Chat-1{number:02d}")
    assert _send_as_owner(app.test_client(), chat_id, "first").status_code == 200
    return chat_id


def test_an_open_chat_is_told_once_of_a_memory_removed_since_its_last_message(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    chat_id = _open_chat(app, 1)
    _remove_memory(app, "Tea")
    client = app.test_client()

    _send_as_owner(client, chat_id, "hi")
    _send_as_owner(client, chat_id, "and then")

    assert messenger.sent[1:] == [(chat_id, f"{_TEA_REMOVED_NOTE}hi"), (chat_id, "and then")]


def test_a_send_with_no_identity_carries_no_note_and_leaves_it_for_the_next_persons_message(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    """A script's, a routine's or another agent's send is nobody's speech, so it neither carries the note nor counts
    as the chat having heard it; nor does the app's own notice, which moves the chat's last-message stamp."""
    chat_id = _open_chat(app, 2)
    _remove_memory(app, "Tea")
    client = app.test_client()

    client.post(f"/api/chats/{chat_id}/message", json={"message": "ping"})
    state_of(app).agent_manager.record_message_sent(ChatId(chat_id))
    _send_as_owner(client, chat_id, "hi")

    assert messenger.sent[1:] == [(chat_id, "ping"), (chat_id, f"{_TEA_REMOVED_NOTE}hi")]


def test_a_command_carries_no_note_and_leaves_it_for_the_next_message(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    chat_id = _open_chat(app, 3)
    _remove_memory(app, "Tea")
    client = app.test_client()

    _send_as_owner(client, chat_id, "!ls")
    _send_as_owner(client, chat_id, "hi")

    assert messenger.sent[1:] == [(chat_id, "!ls"), (chat_id, f"{_TEA_REMOVED_NOTE}hi")]


class _FirstSendFailsMngrMessenger(RecordingMngrMessenger):
    """A recording messenger whose first send fails and whose later sends land."""

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        is_first = not self.sent
        landed = super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)
        return SendFailure(reason=self.failure_reason, kind=self.failure_kind) if is_first else landed


def test_a_refused_send_leaves_the_note_for_the_next_send() -> None:
    """The agent never heard the refused send, so the next one tells it."""
    messenger = _FirstSendFailsMngrMessenger()
    manager, client = _client_over(messenger)
    chat_id = "agent-00000000000000000000000000000104"
    seed_agent_state(manager, chat_id, name="Chat-104")
    manager.record_message_sent(ChatId(chat_id))
    _remove_memory(client.application, "Tea")

    refused = _send_as_owner(client, chat_id, "hi")
    landed = _send_as_owner(client, chat_id, "hi again")

    assert (refused.status_code, landed.status_code) == (500, 200)
    assert messenger.sent == [(chat_id, f"{_TEA_REMOVED_NOTE}hi"), (chat_id, f"{_TEA_REMOVED_NOTE}hi again")]


def _created_with_first_message(client: FlaskClient, route: str) -> str:
    """Create a chat whose first message rides its create, by the create route or an intake, as a person would."""
    if route == "create":
        created = client.post(
            "/api/chats/create", json={"message": "plan my week"}, headers=_identity_header(_OWNER_ACCOUNT)
        )
        assert created.status_code == 201, created.get_json()
        return created.get_json()["chat_id"]
    intake = client.post(
        "/api/chats/intake",
        json={"message": "plan my week", "target": "new_chat"},
        headers=_identity_header(_OWNER_ACCOUNT),
    )
    assert intake.status_code == 200, intake.get_json()
    return _chat_id_of(intake.get_json()["path"])


@pytest.mark.parametrize("route", ["create", "intake"])
def test_a_chat_whose_first_message_rode_its_create_is_told_of_a_later_removal(
    tmp_path: Path, signed_in_account: str, route: str
) -> None:
    """Its agent read the memory index fresh as it started, so it has heard of every removal made before its create,
    and is told of the ones after."""
    messenger = RecordingMngrMessenger()
    app, _log_path = _recording_app_over(tmp_path, messenger)
    client = app.test_client()
    manager = state_of(app).agent_manager
    _remove_memory(app, "Desk")

    chat_id = _created_with_first_message(client, route)
    _wait_for_creates_to_finish(manager)
    _remove_memory(app, "Tea")
    seed_agent_state(manager, chat_id, name="Chat-1", labels={"account": signed_in_account})
    _send_as_owner(client, chat_id, "and then")

    assert messenger.sent[-1] == (chat_id, f"{_TEA_REMOVED_NOTE}and then")


def test_a_send_stop_took_back_leaves_the_chat_untold_and_hands_back_the_words_alone() -> None:
    """Claude is still starting, so the send waits for it, and Stop takes it back: its agent never heard the note,
    so the chat's stamp stays where it was, and the composer gets the words without the note."""
    agent_id = f"agent-{uuid4().hex}"
    state_dir = agent_state_dir(Path(os.environ["MNGR_HOST_DIR"]), agent_id)
    state_dir.mkdir(parents=True)
    agent_info = AgentInfo(
        id=agent_id,
        name="claude-agent",
        state="RUNNING",
        agent_state_dir=state_dir,
        claude_config_dir=state_dir / ".claude",
    )
    messenger = RecordingMngrMessenger()
    manager, client = _client_over(messenger)
    seed_agent_state(manager, agent_id, name="claude-agent", state="RUNNING")
    manager.record_told_of_removals(ChatId(agent_id), 1000.0)
    _remove_memory(client.application, "Tea")
    send_responses: list[Any] = []
    with patch("imbue.chat.server._find_active_agent", return_value=agent_info):
        sender = threading.Thread(target=lambda: send_responses.append(_send_as_owner(client, agent_id, "hello")))
        sender.start()
        wait_until_true(lambda: is_chat_connecting(manager, agent_id), 5, "the send to wait for the agent")

        stopped = client.post(f"/api/chats/{agent_id}/drain-to-composer")
        sender.join(timeout=5)

    assert stopped.get_json() == {"block": "hello"}
    [sent] = send_responses
    assert sent.get_json() == {"status": "withdrawn"}
    assert manager.removals_heard_since(ChatId(agent_id)) == 1000.0
    assert messenger.sent == []


def test_a_chat_this_app_never_created_or_messaged_is_told_of_no_removal(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    chat_id = "agent-00000000000000000000000000000105"
    seed_agent_state(state_of(app).agent_manager, chat_id, name="Chat-105")
    _remove_memory(app, "Tea")

    _send_as_owner(app.test_client(), chat_id, "hi")

    assert messenger.sent == [(chat_id, "hi")]


def test_a_chat_no_person_has_messaged_since_the_note_moved_is_told_from_its_last_message(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    """A chat with no stamp of its own, such as one opened before this stamp was kept, counts from its last
    message."""
    chat_id = "agent-00000000000000000000000000000106"
    seed_agent_state(state_of(app).agent_manager, chat_id, name="Chat-106")
    state_of(app).agent_manager.record_message_sent(ChatId(chat_id))
    _remove_memory(app, "Tea")

    _send_as_owner(app.test_client(), chat_id, "hi")

    assert messenger.sent == [(chat_id, f"{_TEA_REMOVED_NOTE}hi")]


def test_a_room_is_told_of_no_removal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A room's messages are read by every participant there, so the note never goes into one."""
    room_id = "agent-00000000000000000000000000000107"
    client, _messenger = _client_with_account_labeled_chat(
        tmp_path, monkeypatch, room_id, "unused-account", harness=HarnessType.ROOM
    )
    state_of(client.application).agent_manager.record_message_sent(ChatId(room_id))
    _remove_memory(client.application, "Tea")

    sent = _send_as_owner(client, room_id, "hi")

    assert sent.status_code == 200
    events = client.get(f"/api/chats/{room_id}/events").get_json()["events"]
    assert [event["content"] for event in events] == ["hi"]


def test_a_visitors_message_carries_the_note_behind_its_prefix_and_its_annotation_hashes_both(
    app: Flask, messenger: RecordingMngrMessenger
) -> None:
    chat_id = _open_chat(app, 8)
    _remove_memory(app, "Tea")

    app.test_client().post(
        f"/api/chats/{chat_id}/message",
        json={"message": "hi", "message_id": "m-visitor"},
        headers=_identity_header(_VISITOR),
    )

    delivered = f"[from: bob] {_TEA_REMOVED_NOTE}hi"
    assert messenger.sent[-1] == (chat_id, delivered)
    annotation = next(
        annotation
        for annotation in state_of(app).authors.annotations(ChatId(chat_id))
        if annotation.message_id == "m-visitor"
    )
    assert annotation.text_sha256 == text_sha256(delivered)


def test_an_intake_from_a_person_carries_the_note(app: Flask, messenger: RecordingMngrMessenger) -> None:
    chat_id = _open_chat(app, 9)
    _remove_memory(app, "Tea")
    client = app.test_client()

    for message in ("hi", "and then"):
        client.post(
            "/api/chats/intake",
            json={"message": message, "target": "chat", "chat_id": chat_id, "is_delivery_awaited": True},
            headers=_identity_header(_OWNER_ACCOUNT),
        )

    assert messenger.sent[1:] == [(chat_id, f"{_TEA_REMOVED_NOTE}hi"), (chat_id, "and then")]


def test_a_send_held_while_the_chat_switches_agents_carries_the_note_once(tmp_path: Path) -> None:
    """A held send is delivered later, so it is the one that tells the chat."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)
    state_of(app).agent_manager.record_message_sent(ChatId(first))
    _remove_memory(app, "Tea")

    assert _send_as_owner(client, first, "and this").status_code == 202
    assert _send_as_owner(client, first, "and that").status_code == 202

    (listed,) = client.get("/api/chats").get_json()["chats"]
    assert [held["text"] for held in listed["handoff"]["held_sends"]][-2:] == [
        f"{_TEA_REMOVED_NOTE}and this",
        "and that",
    ]


def test_a_send_held_for_a_chat_being_created_carries_the_note_once() -> None:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)
    manager.record_message_sent(chat_id)
    app = client.application
    _remove_memory(app, "Tea")

    _send_as_owner(client, chat_id, "hi")
    _send_as_owner(client, chat_id, "and then")

    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None
    assert [held.text for held in proto.held_sends] == [f"{_TEA_REMOVED_NOTE}hi", "and then"]


def test_a_preview_tells_no_chat_of_a_removal(tmp_path: Path) -> None:
    """A secondary chat's memory folder is read-only, and its chats are the live chat's, which tells them."""
    paths = paths_under_repo_root(tmp_path / "workspace")
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    manager.note_agent_list_known()
    preview = create_application(
        build_test_state(
            agent_manager=manager, memory_folder=MemoryFolder(paths=paths, is_read_only=True), is_secondary=True
        )
    )
    chat_id = "agent-00000000000000000000000000000110"
    seed_agent_state(manager, chat_id, name="Chat-110")
    manager.record_message_sent(ChatId(chat_id))
    _remove_memory(create_application(build_test_state(memory_folder=MemoryFolder(paths=paths))), "Tea")

    _send_as_owner(preview.test_client(), chat_id, "hi")

    assert messenger.sent == [(chat_id, "hi")]


def test_a_visitors_send_to_a_chat_the_app_does_not_know_is_refused_with_nothing_written(app: Flask) -> None:
    """The annotation is a file under the chat's folder, so it is written only once the chat is known to exist
    (the multiplayer spec, section 5.1): a send to an id of the right shape that names no chat, and one to an id of
    the wrong shape (``..``, which would name a folder beside the chats'), both answer 404 and leave nothing."""
    client = app.test_client()
    authors_root = state_of(app).authors.root
    unknown_id = "agent-00000000000000000000000000000099"

    unknown = client.post(
        f"/api/chats/{unknown_id}/message", json={"message": "hello?"}, headers=_identity_header(_VISITOR)
    )
    dotted = client.post("/api/chats/../message", json={"message": "hello?"}, headers=_identity_header(_VISITOR))

    assert (unknown.status_code, dotted.status_code) == (404, 404)
    assert not (authors_root / unknown_id).exists()
    assert not (authors_root.parent / "authors.jsonl").exists()
    assert sorted(path.name for path in authors_root.glob("*")) == []


def test_a_visitors_send_to_a_chat_being_created_is_shown_under_them_without_the_prefix() -> None:
    """The agent the chat gets is handed the prefix; every page, the ones that reconnect included, is sent the
    words and who sent them."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    manager, client = _creating_chat_and_client(chat_id)

    client.post(
        f"/api/chats/{chat_id}/message",
        json={"message": "hello", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )
    client.post(f"/api/chats/{chat_id}/message", json={"message": "and mine", "message_id": "m-2"})

    proto = manager.get_provisional_chat(chat_id)
    assert proto is not None
    assert [held.text for held in proto.held_sends] == ["[from: bob] hello", "and mine"]
    (shown,) = manager.get_provisional_chats_as_shown()
    replayed = provisional_chat_created_message(shown)
    assert [
        {key: held[key] for key in ("message_id", "text", "author", "author_name")} for held in replayed["held_sends"]
    ] == [
        {"message_id": "m-1", "text": "hello", "author": _VISITOR_KEY, "author_name": "bob"},
        {"message_id": "m-2", "text": "and mine", "author": None, "author_name": None},
    ]


def test_me_answers_the_requesters_participant_key(app: Flask) -> None:
    client = app.test_client()
    assert client.get("/api/me").get_json() == {"participant": "owner"}
    assert client.get("/api/me", headers=_identity_header(_VISITOR)).get_json() == {
        "participant": "user:user-bob-4471"
    }
    assert client.get("/api/me", headers=_identity_header(_OWNER_ACCOUNT)).get_json() == {
        "participant": "user:user-owner-9c21"
    }


_AGENT_PICTURE_PATH = "/api/avatars/imbue-character/icon.png?size=64"


_BOB_PICTURE_PATH = "/api/roster/user:user-bob-4471/picture?v=0123456789abcdef"


def _shell_with_bob_and_the_agent(agent_picture_url: str | None) -> FakeShell:
    agent = roster_participant(
        ParticipantKey("workspace-agent"),
        kind=ParticipantKind.WORKSPACE_AGENT,
        display_name="Atlas",
        handle="agent",
        profile_picture_url=agent_picture_url,
    )
    bob = roster_participant(
        ParticipantKey("user:user-bob-4471"), display_name="Bob", profile_picture_url=_BOB_PICTURE_PATH
    )
    return FakeShell(roster_document=RosterDocument(participants=(bob, agent)))


def test_participants_are_the_shells_roster_with_every_picture_on_this_origin(
    config: Config, signed_in_account: str, tmp_path: Path
) -> None:
    """Every picture the shell serves from its own origin (a person's, the agent's) is pointed at this app's picture
    route, keeping the shell URL's query, so the page, whose policy admits no outside image, can show them all."""
    shell = _shell_with_bob_and_the_agent(_AGENT_PICTURE_PATH)
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), chat_files_root=tmp_path)
    client = create_application(build_test_state(config=config, agent_manager=manager, shell=shell)).test_client()

    (bob, agent) = client.get("/api/participants").get_json()["participants"]

    assert (agent["key"], agent["display_name"], agent["handle"]) == ("workspace-agent", "Atlas", "agent")
    assert agent["profile_picture_url"] == "/api/participants/workspace-agent/picture?size=64"
    assert bob["profile_picture_url"] == "/api/participants/user:user-bob-4471/picture?v=0123456789abcdef"


def test_a_participants_picture_is_fetched_from_the_shell_and_relayed_with_its_type_and_caching(
    config: Config, signed_in_account: str, tmp_path: Path
) -> None:
    """The shell is asked at the roster's picture path with the page's own query, so the caching it answers (which
    is relayed) is about the address the page asked under; a key that is nobody's is a 404 here."""
    asked: list[str] = []

    def shell_answers(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path.endswith("icon.png"):
            return httpx.Response(200, content=b"\x89PNG...", headers={"Content-Type": "image/png"})
        if request.url.path == "/api/roster/user:user-bob-4471/picture":
            return httpx.Response(
                200,
                content=b"JPEG...",
                headers={
                    "Content-Type": "image/jpeg",
                    "Cache-Control": "public, max-age=1",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; sandbox",
                },
            )
        return httpx.Response(503, text="starting")

    def app_over(shell: FakeShell) -> FlaskClient:
        manager = AgentManager.build(
            WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), chat_files_root=tmp_path
        )
        state = build_test_state(
            config=config,
            agent_manager=manager,
            shell=shell,
            http_client=httpx.Client(transport=httpx.MockTransport(shell_answers)),
        )
        return create_application(state).test_client()

    # The page asks under the addresses the participants listing hands out: the roster's path with its query.
    pictured = app_over(_shell_with_bob_and_the_agent(_AGENT_PICTURE_PATH))
    relayed = pictured.get("/api/participants/workspace-agent/picture?size=64")
    assert (relayed.status_code, relayed.mimetype, relayed.data) == (200, "image/png", b"\x89PNG...")
    assert asked == [f"{shell_base_url()}{_AGENT_PICTURE_PATH}"]
    # A person's picture comes with the shell's caching, so a versioned one is kept by the page for good, and with
    # the shell's image hardening.
    bobs = pictured.get("/api/participants/user:user-bob-4471/picture?v=0123456789abcdef")
    assert (bobs.status_code, bobs.mimetype, bobs.data, bobs.headers["Cache-Control"]) == (
        200,
        "image/jpeg",
        b"JPEG...",
        "public, max-age=1",
    )
    assert (bobs.headers["X-Content-Type-Options"], bobs.headers["Content-Security-Policy"]) == (
        "nosniff",
        "default-src 'none'; sandbox",
    )
    assert asked[-1] == f"{shell_base_url()}{_BOB_PICTURE_PATH}"
    # A stale page asks under an older version, or none: the shell is asked under that, not the roster's.
    pictured.get("/api/participants/user:user-bob-4471/picture?v=old")
    pictured.get("/api/participants/user:user-bob-4471/picture")
    assert asked[-2:] == [
        f"{shell_base_url()}/api/roster/user:user-bob-4471/picture?v=old",
        f"{shell_base_url()}/api/roster/user:user-bob-4471/picture",
    ]
    # A key that is nobody's, or not a key at all, has no picture here, and neither has a roster that names none.
    unpictured = app_over(_shell_with_bob_and_the_agent(None))
    assert unpictured.get("/api/participants/user:user-nobody/picture").status_code == 404
    assert unpictured.get("/api/participants/not%20a%20key/picture").status_code == 404
    # A query the listing never handed out (one that is not ASCII) names no picture either, rather than failing.
    garbled = pictured.get(
        "/api/participants/user:user-bob-4471/picture", environ_overrides={"QUERY_STRING": "v=\xe9"}
    )
    assert garbled.status_code == 404
    assert unpictured.get("/api/participants/workspace-agent/picture").status_code == 404

    # A shell that does not answer the picture with a success is a bad gateway, not this app's failure.
    refused = app_over(_shell_with_bob_and_the_agent("/api/avatars/other/missing.svg")).get(
        "/api/participants/workspace-agent/picture"
    )
    assert refused.status_code == 502


# Rooms and mentions (the multiplayer spec, section 7).

_JOSH = RequestIdentity(owner=True, user_id="user-josh-0001", email="josh@example.com")
_MAIN_ID = "agent-00000000000000000000000000000041"
_LOUNGE_ID = "agent-00000000000000000000000000000042"


def _peopled_app(
    tmp_path: Path,
    messenger: RecordingMngrMessenger,
    imbue_studio_gateway: GatewayAccess | None = None,
    is_secondary: bool = False,
) -> Flask:
    """An app whose shell answers a roster of Josh (the owner), Bob, and the workspace agent Atlas, with a running
    main chat Josh started and a room, the Lounge, whose agent's state dir is on disk; ``imbue_studio_gateway`` is
    where the owner's notifications go, when given, and ``is_secondary`` makes it a preview's chat app."""
    shell = FakeShell(
        roster_document=RosterDocument(
            participants=(
                roster_participant(ParticipantKey("user:user-josh-0001"), display_name="Josh", is_owner=True),
                roster_participant(ParticipantKey("user:user-bob-4471"), display_name="Bob"),
                roster_participant(
                    ParticipantKey("workspace-agent"),
                    kind=ParticipantKind.WORKSPACE_AGENT,
                    display_name="Atlas",
                    handle="agent",
                ),
            )
        )
    )
    manager = AgentManager.build(
        WebSocketBroadcaster(),
        messenger=messenger,
        chat_files_root=tmp_path / "chats",
        imbue_studio_gateway=imbue_studio_gateway,
    )
    state = build_test_state(agent_manager=manager, shell=shell, is_secondary=is_secondary)
    manager.note_agent_list_known()
    seed_agent_state(manager, _MAIN_ID, name="Main", labels={"display_name": "Main"})
    seed_agent_state(manager, _LOUNGE_ID, name="Lounge", harness=HarnessType.ROOM, labels={"display_name": "Lounge"})
    agent_state_dir(get_host_dir(), _LOUNGE_ID).mkdir(parents=True, exist_ok=True)
    app = create_application(state)
    assert manager.make_main_chat(ChatId(_MAIN_ID))
    return app


def test_a_chats_snapshot_names_who_has_written_in_it_once_in_order_of_first_message(tmp_path: Path) -> None:
    """The snapshot's ``participants`` (the multiplayer spec, section 5.4): each annotated sender once, in order of
    first message -- the owner's page sends included, scripts' and the workspace agent's never."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    client = app.test_client()
    listed = {chat["chat_id"]: chat for chat in client.get("/api/chats").get_json()["chats"]}
    assert listed[_MAIN_ID]["participants"] == []

    client.post(f"/api/chats/{_MAIN_ID}/message", json={"message": "a script's words"})
    client.post(f"/api/chats/{_MAIN_ID}/message", json={"message": "hello"}, headers=_identity_header(_JOSH))
    client.post(f"/api/chats/{_MAIN_ID}/message", json={"message": "hi"}, headers=_identity_header(_VISITOR))
    client.post(f"/api/chats/{_MAIN_ID}/message", json={"message": "again"}, headers=_identity_header(_JOSH))

    listed_after = {chat["chat_id"]: chat for chat in client.get("/api/chats").get_json()["chats"]}
    assert listed_after[_MAIN_ID]["participants"] == ["user:user-josh-0001", "user:user-bob-4471"]


def _room_events(client: FlaskClient) -> list[dict[str, Any]]:
    return client.get(f"/api/chats/{_LOUNGE_ID}/events").get_json()["events"]


def _post_into_room_as_the_agent(text: str) -> None:
    """What ``mngr message <room>`` comes to: the room's reader appends the typed text as the workspace agent's."""
    state_dir = agent_state_dir(get_host_dir(), _LOUNGE_ID)
    author, name, said = room_agent.author_of_typed_text(text)
    room_agent.ensure_header(state_dir / room_agent.TRANSCRIPT_RELATIVE_PATH, _LOUNGE_ID)
    room_agent.append_record(
        state_dir / room_agent.TRANSCRIPT_RELATIVE_PATH,
        room_agent.step_record(said, author, name, room_agent.now_iso()),
    )


def test_a_room_lists_as_one_and_its_page_reads_and_posts_through_the_chat_routes(tmp_path: Path) -> None:
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    client = app.test_client()
    listed = {chat["chat_id"]: chat for chat in client.get("/api/chats").get_json()["chats"]}
    assert listed[_LOUNGE_ID]["kind"] == "room" and listed[_MAIN_ID]["kind"] == "agent"
    assert listed[_LOUNGE_ID]["active_agent"]["harness"] == "room"

    bob = client.post(
        f"/api/chats/{_LOUNGE_ID}/message",
        json={"message": "hi all", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )
    josh = client.post(f"/api/chats/{_LOUNGE_ID}/message", json={"message": "hey Bob", "message_id": "m-2"})

    assert (bob.status_code, josh.status_code) == (200, 200)
    # A room's message is appended to its transcript, never typed into a pane, and carries no prefix.
    assert messenger.sent == []
    events = _room_events(client)
    assert [event["content"] for event in events] == ["hi all", "hey Bob"]
    assert (events[0]["author"], events[0]["author_name"], events[0]["message_id"]) == (
        "user:user-bob-4471",
        "Bob",
        "m-1",
    )
    assert "author" not in events[1] and events[1]["message_id"] == "m-2"
    assert all(event["type"] == "user_message" and event["agent_id"] == _LOUNGE_ID for event in events)
    assert client.post(f"/api/chats/{_LOUNGE_ID}/make-main").status_code == 409


def test_a_mention_of_the_agent_from_a_room_reaches_the_main_chat_prefixed_until_the_agent_answers(
    tmp_path: Path,
) -> None:
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    client = app.test_client()
    manager = state_of(app).agent_manager

    client.post(
        f"/api/chats/{_LOUNGE_ID}/message",
        json={"message": "@agent what time is it?", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )

    wait_until_true(lambda: len(messenger.sent) == 1, 10.0, "the mention to reach the main chat")
    assert messenger.sent == [(_MAIN_ID, author_prefix("Bob", "Lounge") + "@agent what time is it?")]
    lounge = manager.get_chat_snapshot(_LOUNGE_ID)
    assert lounge is not None and lounge.awaiting_chat_ids == (ChatId(_MAIN_ID),)
    # The main chat's turn will be stamped with Bob, not with the owner.
    annotations = state_of(app).authors.annotations(ChatId(_MAIN_ID))
    assert [str(annotation.author) for annotation in annotations] == ["user:user-bob-4471"]

    _post_into_room_as_the_agent("It is noon.")

    wait_until_true(
        lambda: (snapshot := manager.get_chat_snapshot(_LOUNGE_ID)) is not None and snapshot.awaiting_chat_ids == (),
        10.0,
        "the room to stop waiting once its agent answered",
    )
    answered = _room_events(client)[-1]
    assert (answered["content"], answered["author"], answered["author_name"]) == (
        "It is noon.",
        "workspace-agent",
        "Atlas",
    )


def test_a_mention_of_a_person_in_a_room_is_pending_until_a_page_of_theirs_watches_it(tmp_path: Path) -> None:
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()

    client.post(
        f"/api/chats/{_LOUNGE_ID}/message",
        json={"message": "@Josh are you around?", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )

    pending = client.get("/api/mentions/pending", headers=_identity_header(_JOSH)).get_json()["mentions"]
    assert pending == [{"chat_id": _LOUNGE_ID, "message_id": "m-1", "sender": "user:user-bob-4471"}]
    assert client.get("/api/mentions/pending", headers=_identity_header(_VISITOR)).get_json()["mentions"] == []
    client.post(
        f"/api/chats/{_LOUNGE_ID}/presence",
        json=_presence_body("visible", "page-josh", is_focused=True),
        headers=_identity_header(_JOSH),
    )
    assert client.get("/api/mentions/pending", headers=_identity_header(_JOSH)).get_json()["mentions"] == []


def test_an_owner_page_under_the_owner_key_reads_and_clears_a_mention_recorded_under_their_account(
    tmp_path: Path,
) -> None:
    """A mention is recorded under the roster's key for the owner (``user:<id>`` on a shared workspace) while an
    owner page whose header carries no user id asks under ``owner`` (the multiplayer spec, S12): both of the
    owner's keys are read, and looking at the chat clears under both."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()
    state = state_of(app)
    anonymous_owner = {IDENTITY_HEADER: '{"owner": true}'}
    state.mentions.record(
        ParticipantKey("user:user-josh-0001"), ChatId(_LOUNGE_ID), "m-1", ParticipantKey(_VISITOR_KEY)
    )
    state.mentions.record(ParticipantKey("owner"), ChatId(_LOUNGE_ID), "m-2", ParticipantKey(_VISITOR_KEY))

    pending = client.get("/api/mentions/pending", headers=anonymous_owner).get_json()["mentions"]
    assert [mention["message_id"] for mention in pending] == ["m-2", "m-1"]
    assert client.get("/api/mentions/pending", headers=_identity_header(_VISITOR)).get_json()["mentions"] == []
    client.post(
        f"/api/chats/{_LOUNGE_ID}/presence",
        json=_presence_body("visible", "page-owner", is_focused=True),
        headers=anonymous_owner,
    )
    assert client.get("/api/mentions/pending", headers=anonymous_owner).get_json()["mentions"] == []
    assert client.get("/api/mentions/pending", headers=_identity_header(_JOSH)).get_json()["mentions"] == []


def test_destroying_a_room_drops_its_mentions_from_everyones_file(tmp_path: Path) -> None:
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    state = state_of(app)
    room_id = f"agent-{uuid4().hex}"
    other_id = f"agent-{uuid4().hex}"
    seed_agent_state(state.agent_manager, room_id, name="Lounge", harness=HarnessType.ROOM)
    state.mentions.record(ParticipantKey("user:user-josh-0001"), ChatId(room_id), "m-1", ParticipantKey(_VISITOR_KEY))
    state.mentions.record(ParticipantKey(_VISITOR_KEY), ChatId(room_id), "m-2", ParticipantKey("user:user-josh-0001"))
    state.mentions.record(ParticipantKey(_VISITOR_KEY), ChatId(other_id), "m-3", ParticipantKey("user:user-josh-0001"))

    assert client.post(f"/api/chats/{room_id}/destroy").status_code == 200

    assert state.mentions.pending(ParticipantKey("user:user-josh-0001")) == ()
    assert [mention.chat_id for mention in state.mentions.pending(ParticipantKey(_VISITOR_KEY))] == [other_id]


def test_the_agents_earlier_post_into_a_room_nobody_had_open_answers_what_the_room_asked(tmp_path: Path) -> None:
    """A room's wait on a chat is cleared by the agent's post into it when the room's watcher is first built (the
    backlog scan), not only by a post the live watcher sees (the multiplayer spec, section 7.4)."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    state = state_of(app)
    manager = state.agent_manager
    manager.note_chat_awaiting(ChatId(_LOUNGE_ID), ChatId(_MAIN_ID))
    _post_into_room_as_the_agent("Done, see the file.")
    waiting = manager.get_chat_snapshot(_LOUNGE_ID)
    assert waiting is not None and waiting.awaiting_chat_ids == (ChatId(_MAIN_ID),)
    lounge = manager.get_active_agent_info(ChatId(_LOUNGE_ID))
    assert lounge is not None

    state.get_or_create_watcher(lounge)

    answered = manager.get_chat_snapshot(_LOUNGE_ID)
    assert answered is not None and answered.awaiting_chat_ids == ()


def test_a_mention_of_the_owner_in_a_room_is_told_to_the_imbue_studio_app_as_the_rooms_own_agent(
    tmp_path: Path,
) -> None:
    gateway = RecordingGateway(status=200)
    with serve_app(gateway.application) as served:
        access = GatewayAccess(
            base_url=served.http_url, password=SecretStr("gateway-password-7731"), permissions_override=None
        )
        app = _peopled_app(tmp_path, RecordingMngrMessenger(), imbue_studio_gateway=access)
        client = app.test_client()
        try:
            client.post(
                f"/api/chats/{_LOUNGE_ID}/message",
                json={"message": "@Josh look at this", "message_id": "m-1"},
                headers=_identity_header(_VISITOR),
            )
            wait_until_true(lambda: len(gateway.received) == 1, 10.0, "the owner's notification to be posted")
        finally:
            state_of(app).shutdown()
    (received,) = gateway.received
    assert received.path == f"/minds-api-proxy/api/v1/agents/{_LOUNGE_ID}/notifications"
    assert received.body == {
        "title": "Bob mentioned you in Lounge",
        "message": "@Josh look at this",
        "destination": {"type": "minds:focus-chat", "chatId": _LOUNGE_ID},
    }


def test_the_owners_mention_notification_leaves_out_a_dictated_messages_note(tmp_path: Path) -> None:
    gateway = RecordingGateway(status=200)
    dictated = (
        "@Josh look at this\n\n"
        "<dictation-note>\nSome of this message was dictated, so read it leniently.\n</dictation-note>"
    )
    with serve_app(gateway.application) as served:
        access = GatewayAccess(
            base_url=served.http_url, password=SecretStr("gateway-password-7731"), permissions_override=None
        )
        app = _peopled_app(tmp_path, RecordingMngrMessenger(), imbue_studio_gateway=access)
        client = app.test_client()
        try:
            client.post(
                f"/api/chats/{_LOUNGE_ID}/message",
                json={"message": dictated, "message_id": "m-1"},
                headers=_identity_header(_VISITOR),
            )
            wait_until_true(lambda: len(gateway.received) == 1, 10.0, "the owner's notification to be posted")
        finally:
            state_of(app).shutdown()
    (received,) = gateway.received
    assert received.body["message"] == "@Josh look at this"


def test_a_mention_in_an_agent_chat_is_a_word_the_agent_reads_and_nothing_more(tmp_path: Path) -> None:
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    client = app.test_client()

    client.post(
        f"/api/chats/{_MAIN_ID}/message",
        json={"message": "@Josh @agent see this", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )

    assert messenger.sent == [(_MAIN_ID, author_prefix("Bob") + "@Josh @agent see this")]
    assert client.get("/api/mentions/pending", headers=_identity_header(_JOSH)).get_json()["mentions"] == []
    main = state_of(app).agent_manager.get_chat_snapshot(_MAIN_ID)
    assert main is not None and main.awaiting_chat_ids == ()


def test_the_handle_table_lists_the_people_the_agent_and_every_chat_by_title(tmp_path: Path) -> None:
    client = _peopled_app(tmp_path, RecordingMngrMessenger()).test_client()

    handles = client.get("/api/mentions").get_json()["handles"]

    assert [(entry["handle"], entry["kind"]) for entry in handles] == [
        ("Josh", "person"),
        ("Bob", "person"),
        ("agent", "workspace_agent"),
        ("Main", "chat"),
        ("Lounge", "chat"),
    ]


def _fake_shell_of(app: Flask) -> FakeShell:
    shell = state_of(app).shell
    assert isinstance(shell, FakeShell)
    return shell


def test_a_persons_send_raises_a_bubble_over_their_entry_naming_the_people_it_mentions(tmp_path: Path) -> None:
    """Every message a person sends raises a bubble for the tray (the multiplayer spec, section 6.5): in a room the
    people it mentions ride with it, so their clients mark it; in an agent chat a handle is a word."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()
    shell = _fake_shell_of(app)

    assert (
        client.post(
            f"/api/chats/{_LOUNGE_ID}/message",
            json={"message": "@Josh @agent look at this", "message_id": "m-1"},
            headers=_identity_header(_VISITOR),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/chats/{_MAIN_ID}/message",
            json={"message": "@Bob is right", "message_id": "m-2"},
            headers=_identity_header(_JOSH),
        ).status_code
        == 200
    )

    wait_until_true(lambda: len(shell.bubbles) == 2, 10.0, "both bubbles to reach the shell")
    assert [
        (str(bubble.speaker), bubble.chat_id, bubble.chat_title, bubble.text, bubble.message_id, bubble.mentions)
        for bubble in shell.bubbles
    ] == [
        ("user:user-bob-4471", _LOUNGE_ID, "Lounge", "@Josh @agent look at this", "m-1", ("user:user-josh-0001",)),
        ("user:user-josh-0001", _MAIN_ID, "Main", "@Bob is right", "m-2", ()),
    ]
    assert {bubble.kind for bubble in shell.bubbles} == {BubbleKind.MESSAGE}


def test_a_send_no_proxy_vouched_for_raises_no_bubble_and_its_mentions_act_on_nothing(tmp_path: Path) -> None:
    """A send with no identity header (a script's: the background-task report, a routine's) is nobody's speech
    (the multiplayer spec, section 6.5): no bubble rises for it, and an ``@agent`` in a room send of that kind
    sends the main chat nothing; the same sends under a visitor's header do both."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    client = app.test_client()
    shell = _fake_shell_of(app)
    report = "<background-task-report>the build is green</background-task-report>"

    headerless_agent = client.post(f"/api/chats/{_MAIN_ID}/message", json={"message": report, "message_id": "m-1"})
    headerless_room = client.post(
        f"/api/chats/{_LOUNGE_ID}/message", json={"message": "@agent is it green?", "message_id": "m-2"}
    )
    visitor_agent = client.post(
        f"/api/chats/{_MAIN_ID}/message",
        json={"message": "thanks", "message_id": "m-3"},
        headers=_identity_header(_VISITOR),
    )
    visitor_room = client.post(
        f"/api/chats/{_LOUNGE_ID}/message",
        json={"message": "@agent is it green?", "message_id": "m-4"},
        headers=_identity_header(_VISITOR),
    )

    assert [r.status_code for r in (headerless_agent, headerless_room, visitor_agent, visitor_room)] == [200] * 4
    wait_until_true(lambda: len(messenger.sent) == 3, 10.0, "the visitor's mention to reach the main chat")
    assert messenger.sent == [
        (_MAIN_ID, report),
        (_MAIN_ID, author_prefix("Bob") + "thanks"),
        (_MAIN_ID, author_prefix("Bob", "Lounge") + "@agent is it green?"),
    ]
    wait_until_true(lambda: len(shell.bubbles) == 2, 10.0, "the visitor's bubbles to reach the shell")
    assert [(str(bubble.speaker), bubble.message_id) for bubble in shell.bubbles] == [
        ("user:user-bob-4471", "m-3"),
        ("user:user-bob-4471", "m-4"),
    ]
    lounge = state_of(app).agent_manager.get_chat_snapshot(_LOUNGE_ID)
    assert lounge is not None and lounge.awaiting_chat_ids == (ChatId(_MAIN_ID),)


def test_only_the_agents_room_posts_reach_the_tray_naming_the_people_they_mention(tmp_path: Path) -> None:
    """The agent's post into a room is posted to the tray with the people it mentions, whose clients raise it as a
    bubble (the multiplayer spec, section 6.5); its turns in an agent chat and a retired agent's words post none."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    state = state_of(app)
    shell = _fake_shell_of(app)
    turn = {"type": "assistant_message", "event_id": "e-1", "agent_id": _MAIN_ID, "text": "Looking into it."}
    room_post = {"type": "user_message", "event_id": "e-2", "content": "It is noon.", "author": "workspace-agent"}
    mentioning = {**room_post, "event_id": "e-3", "content": "@Josh @Bob done, and @agent is me."}

    state.post_agents_room_posts(ChatId(_MAIN_ID), _MAIN_ID, [turn])
    state.post_agents_room_posts(ChatId(_LOUNGE_ID), "agent-00000000000000000000000000000099", [room_post])
    state.post_agents_room_posts(
        ChatId(_LOUNGE_ID), _LOUNGE_ID, [room_post, {**room_post, "event_id": "e-4", "content": " "}]
    )
    state.post_agents_room_posts(ChatId(_LOUNGE_ID), _LOUNGE_ID, [mentioning])

    wait_until_true(lambda: len(shell.bubbles) == 2, 10.0, "the agent's room posts to reach the shell")
    assert [
        (str(bubble.speaker), bubble.chat_id, bubble.chat_title, bubble.text, bubble.message_id, bubble.mentions)
        for bubble in shell.bubbles
    ] == [
        ("workspace-agent", _LOUNGE_ID, "Lounge", "It is noon.", "e-2", ()),
        (
            "workspace-agent",
            _LOUNGE_ID,
            "Lounge",
            "@Josh @Bob done, and @agent is me.",
            "e-3",
            (ParticipantKey("user:user-josh-0001"), ParticipantKey("user:user-bob-4471")),
        ),
    ]
    assert {bubble.kind for bubble in shell.bubbles} == {BubbleKind.MESSAGE}


def test_a_chats_notification_raises_a_notification_bubble_over_the_agents_entry(tmp_path: Path) -> None:
    """The notify script tells the chat app about each notification it sends (the multiplayer spec, section 6.5):
    the chat app raises it over the agent's entry, under the chat's title, the optional title as its prefix."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()
    shell = _fake_shell_of(app)

    plain = client.post(f"/api/chats/{_MAIN_ID}/notification", json={"message": "The report is ready."})
    titled = client.post(
        f"/api/chats/{_LOUNGE_ID}/notification", json={"message": "All 412 passed.", "title": "Test run"}
    )

    assert (plain.status_code, titled.status_code) == (200, 200)
    wait_until_true(lambda: len(shell.bubbles) == 2, 10.0, "both notifications to reach the shell")
    assert [
        (str(bubble.speaker), bubble.chat_id, bubble.chat_title, bubble.text, bubble.mentions, bubble.kind)
        for bubble in shell.bubbles
    ] == [
        ("workspace-agent", _MAIN_ID, "Main", "The report is ready.", (), BubbleKind.NOTIFICATION),
        ("workspace-agent", _LOUNGE_ID, "Lounge", "Test run: All 412 passed.", (), BubbleKind.NOTIFICATION),
    ]
    assert shell.bubbles[0].message_id != shell.bubbles[1].message_id


def test_a_notification_is_taken_only_from_loopback_for_a_chat_there_is_with_something_to_say(tmp_path: Path) -> None:
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()
    shell = _fake_shell_of(app)
    unknown_chat = "agent-00000000000000000000000000000099"

    remote = client.post(
        f"/api/chats/{_MAIN_ID}/notification", json={"message": "hi"}, environ_base={"REMOTE_ADDR": "10.0.0.7"}
    )
    unknown = client.post(f"/api/chats/{unknown_chat}/notification", json={"message": "hi"})
    not_an_id = client.post("/api/chats/not-an-agent/notification", json={"message": "hi"})
    empty = client.post(f"/api/chats/{_MAIN_ID}/notification", json={"message": ""})

    assert [response.status_code for response in (remote, unknown, not_an_id, empty)] == [403, 404, 404, 400]
    assert shell.bubbles == []


def test_a_secondary_chat_app_takes_a_notification_and_raises_no_bubble(tmp_path: Path) -> None:
    app = _peopled_app(tmp_path, RecordingMngrMessenger(), is_secondary=True)

    response = app.test_client().post(f"/api/chats/{_MAIN_ID}/notification", json={"message": "hi"})

    assert response.status_code == 200
    assert _fake_shell_of(app).bubbles == []


def test_the_limit_retry_route_refuses_a_failure_it_cannot_answer_with_its_reason(tmp_path: Path) -> None:
    """The failed turn's card shows the refusal's detail, so it has to come back as a 409 carrying it."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()

    armed = client.put(f"/api/chats/{_MAIN_ID}/limit-retry", json={"failed_event_id": "failure-1"})

    assert armed.status_code == 409
    assert armed.get_json()["detail"] == f"Chat '{_MAIN_ID}' has no usage-limit failure 'failure-1'"
    snapshot = state_of(app).agent_manager.get_chat_snapshot(ChatId(_MAIN_ID))
    assert snapshot is not None and snapshot.active_agent.limit_retry is None
    assert client.delete(f"/api/chats/{_MAIN_ID}/limit-retry").status_code == 200


def test_every_chat_list_push_tells_the_shell_what_each_chat_is_doing(tmp_path: Path) -> None:
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    shell = _fake_shell_of(app)

    # A chat-list push with no mngr behind it: the room starting to wait on the main chat.
    state_of(app).agent_manager.note_chat_awaiting(ChatId(_LOUNGE_ID), ChatId(_MAIN_ID))

    wait_until_true(lambda: bool(shell.chats_activity), 10.0, "the chats' activity to reach the shell")
    latest = shell.chats_activity[-1]
    assert sorted((chat.chat_id, chat.title, chat.kind.value) for chat in latest.chats) == sorted(
        [(_MAIN_ID, "Main", "agent"), (_LOUNGE_ID, "Lounge", "room")]
    )


def test_a_mention_intake_drafts_into_the_lounge_there_is(tmp_path: Path) -> None:
    """A click on a person in the desktop's tray (the multiplayer spec, section 7.5): the chat app's ``lounge``
    launch path drafts ``@<handle> `` into the Lounge, unsent, held for the root to put in the composer."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    client = app.test_client()

    response = _intake(client, message="@Bob ", target="lounge", is_draft="true")

    assert response.status_code == 200
    path = response.get_json()["path"]
    assert _chat_id_of(path) == _LOUNGE_ID
    applied = client.post(f"/api/chats/intakes/{_token_of(path)}/apply", json={})
    assert applied.status_code == 200
    assert applied.get_json()["composer_text"] == "@Bob "
    assert applied.get_json()["chat_id"] == _LOUNGE_ID


def test_a_mention_intake_makes_the_lounge_when_there_is_none(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-00000000000000000000000000000123")
    _register_agent(app, "agent-00000000000000000000000000000123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager

    response = _intake(client, message="@Bob ", target="lounge", is_draft="true")

    assert response.status_code == 200
    path = response.get_json()["path"]
    chat_id = _chat_id_of(path)
    provisional = agent_manager.get_provisional_chat(chat_id)
    assert provisional is not None and provisional.name == "Lounge"
    assert provisional.phase is ProvisionalChatPhase.CREATING
    # A second click while the room is still being created lands in the same Lounge.
    again = _intake(client, message="@Carol ", target="lounge", is_draft="true")
    assert _chat_id_of(again.get_json()["path"]) == chat_id


_DOCS_CHAT_ID = "agent-00000000000000000000000000000077"


def test_an_app_chat_intake_opens_the_chat_titled_for_the_app_and_makes_it_on_the_default_account(
    app: Flask, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A window's "Chat about this app" (the multiplayer spec, section 9.2): the chat titled "<display name> Chat" is
    created on the default account when there is none, never auto-named, and the intake is held as a draft that
    prefills the composer with the lead-in naming the app, beside the hint; a second press lands in the same chat
    while it is still being made."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-00000000000000000000000000000123")
    _register_agent(app, "agent-00000000000000000000000000000123", "primary", "RUNNING")
    agent_manager: AgentManager = state_of(app).agent_manager

    response = _intake(client, target="app_chat", app="docs", app_display_name="Docs")

    assert response.status_code == 200, response.get_json()
    path = response.get_json()["path"]
    chat_id = _chat_id_of(path)
    provisional = agent_manager.get_provisional_chat(chat_id)
    assert provisional is not None
    assert provisional.name == "Docs Chat"
    assert provisional.phase is ProvisionalChatPhase.CREATING
    assert provisional.message == ""
    token = _token_of(path)
    held = client.get(f"/api/chats/intakes/{token}").get_json()
    assert (held["chat_id"], held["message"], held["is_draft"], held["hint"]) == (
        chat_id,
        "Change something about the Docs app: ",
        True,
        "How do you want to change Docs?",
    )
    again = _intake(client, target="app_chat", app="docs", app_display_name="Docs")
    assert _chat_id_of(again.get_json()["path"]) == chat_id
    applied = client.post(f"/api/chats/intakes/{token}/apply", json={})
    assert applied.status_code == 200
    assert applied.get_json() == {
        "path": f"/?chat={chat_id}",
        "chat_id": chat_id,
        "composer_text": "Change something about the Docs app: ",
        "first_message": None,
        "hint": "How do you want to change Docs?",
    }
    assert provisional.labels == {"app_chat": "docs"}
    assert _intake(client, target="app_chat", app="docs").status_code == 400
    assert _intake(client, target="app_chat", app_display_name="Docs").status_code == 400


def test_an_app_chat_intake_finds_the_chat_by_its_label_else_its_title_and_the_chat_app_opens_chat_chat(
    tmp_path: Path,
) -> None:
    """The chat about an app is found by the ``app_chat`` label carrying the app's registered name, whatever it has
    been retitled to, else by the title "<display name> Chat" (a chat so named by hand, or from before the label)."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    manager = state_of(app).agent_manager
    seed_agent_state(manager, _DOCS_CHAT_ID, name="Docs Chat", labels={"display_name": "Docs Chat"})
    client = app.test_client()

    response = _intake(client, target="app_chat", app="docs", app_display_name="Docs")

    assert _chat_id_of(response.get_json()["path"]) == _DOCS_CHAT_ID
    labelled_id = "agent-00000000000000000000000000000078"
    seed_agent_state(
        manager, labelled_id, name="Notes Chat", labels={"display_name": "Notes, renamed", "app_chat": "notes"}
    )
    by_label = _intake(client, target="app_chat", app="notes", app_display_name="Notes")
    assert _chat_id_of(by_label.get_json()["path"]) == labelled_id
    # The Lounge is titled "Lounge", not "Lounge Chat", so an app so named gets a chat of its own.
    other = _intake(client, target="app_chat", app="lounge", app_display_name="Lounge")
    assert _chat_id_of(other.get_json()["path"]) != _LOUNGE_ID
    # The chat app's own windows ask for "Chat Chat".
    own = _intake(client, target="app_chat", app="chat", app_display_name="Chat")
    own_id = _chat_id_of(own.get_json()["path"])
    minted = manager.get_provisional_chat(own_id)
    assert minted is not None and minted.name == "Chat Chat"


def test_an_app_chat_intake_finds_a_title_the_create_would_refuse_as_taken(tmp_path: Path) -> None:
    """The title fallback matches by the rule the create refuses a taken name by (canonical forms compared
    case-insensitively): a chat titled "docs chat" or "Docs-Chat" by hand is the chat about Docs, rather than a name
    the create of "Docs Chat" is refused beside on every press."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    manager = state_of(app).agent_manager
    seed_agent_state(manager, _DOCS_CHAT_ID, name="docs-chat", labels={"display_name": "docs chat"})
    canonical_id = "agent-00000000000000000000000000000079"
    seed_agent_state(manager, canonical_id, name="Notes-Chat")
    client = app.test_client()

    by_case_variant = _intake(client, target="app_chat", app="docs", app_display_name="Docs")
    by_true_name = _intake(client, target="app_chat", app="notes", app_display_name="Notes")

    assert by_case_variant.status_code == 200, by_case_variant.get_json()
    assert _chat_id_of(by_case_variant.get_json()["path"]) == _DOCS_CHAT_ID
    assert by_true_name.status_code == 200, by_true_name.get_json()
    assert _chat_id_of(by_true_name.get_json()["path"]) == canonical_id


def test_an_app_chat_intake_with_nothing_signed_in_mints_the_titled_chat_awaiting_its_first_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, test_client = _signed_out_app(tmp_path, monkeypatch)

    response = test_client.post(
        "/api/chats/intake", json={"target": "app_chat", "app": "docs", "app_display_name": "Docs"}
    )

    assert response.status_code == 200, response.get_json()
    path = response.get_json()["path"]
    chat_id = _chat_id_of(path)
    provisional = manager.get_provisional_chat(chat_id)
    assert provisional is not None
    assert (provisional.name, provisional.phase, provisional.account_id, provisional.labels) == (
        "Docs Chat",
        ProvisionalChatPhase.AWAITING_FIRST_SEND,
        "",
        {"app_chat": "docs"},
    )
    applied = test_client.post(f"/api/chats/intakes/{_token_of(path)}/apply", json={})
    assert applied.get_json()["hint"] == "How do you want to change Docs?"
    # The prefill is a draft, never the first message: it must not launch the awaiting chat by itself.
    assert applied.get_json()["composer_text"] == "Change something about the Docs app: "
    assert applied.get_json()["first_message"] is None


# An ask as the shell sends it: the assist command first, then where it was pressed, then the task (kept short
# enough for a bubble to carry whole).
_ASK = "/assist This is about the Docs app (`docs`, window `win-1`).\n\nThe preview couldn't load. Fix it."


def _ask_about_docs(client: FlaskClient, **fields: object) -> Any:
    """An ask from a page of the Docs app, answered once its send was accepted or refused."""
    ask = {
        "message": _ASK,
        "target": "app_chat",
        "app": "docs",
        "app_display_name": "Docs",
        "is_delivery_awaited": True,
    }
    return _intake(client, **{**ask, **fields})


@pytest.mark.parametrize(
    "docs_chat_labels",
    [
        pytest.param({"display_name": "Docs, renamed", "app_chat": "docs"}, id="by-its-label"),
        pytest.param({"display_name": "Docs Chat"}, id="by-its-title"),
    ],
)
def test_an_app_ask_is_sent_to_the_agent_chat_about_the_app(tmp_path: Path, docs_chat_labels: dict[str, str]) -> None:
    """An ask from a page of an app goes to the chat about that app, found as ``app_chat`` finds it, as a message
    through the ordinary send path, exactly as the shell wrote it: nothing is drafted, and no chat is made."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    manager = state_of(app).agent_manager
    seed_agent_state(manager, _DOCS_CHAT_ID, name="Docs-Chat", labels=docs_chat_labels)
    chat_count = len(manager.get_chat_snapshots())

    response = _ask_about_docs(app.test_client())

    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"path": f"/?chat={_DOCS_CHAT_ID}"}
    assert messenger.sent == [(_DOCS_CHAT_ID, _ASK)]
    assert len(manager.get_chat_snapshots()) == chat_count
    assert manager.get_provisional_chats() == []


def test_an_app_chat_intake_is_an_ask_only_with_a_text(tmp_path: Path) -> None:
    """One launch path serves both: with no text it is the window's "Chat about this app" (the chat about the app,
    opened with its composer prefilled and nothing sent), and with a text it is an ask, sent to that chat."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    seed_agent_state(state_of(app).agent_manager, _DOCS_CHAT_ID, name="Docs-Chat", labels={"app_chat": "docs"})
    client = app.test_client()

    pressed = _ask_about_docs(client, message="")

    assert pressed.status_code == 200, pressed.get_json()
    path = pressed.get_json()["path"]
    assert _chat_id_of(path) == _DOCS_CHAT_ID
    applied = client.post(f"/api/chats/intakes/{_token_of(path)}/apply", json={}).get_json()
    assert applied["composer_text"] == "Change something about the Docs app: "
    assert messenger.sent == []

    asked = _ask_about_docs(client)

    assert asked.get_json() == {"path": f"/?chat={_DOCS_CHAT_ID}"}
    assert messenger.sent == [(_DOCS_CHAT_ID, _ASK)]


@pytest.mark.parametrize(
    "target_fields",
    [
        pytest.param({"target": "main_chat"}, id="the-main-chat"),
        pytest.param({"target": "chat", "chat_id": _MAIN_ID}, id="a-named-chat"),
    ],
)
def test_an_intake_that_is_not_an_app_ask_is_sent_as_it_arrived_though_it_names_an_app(
    tmp_path: Path, target_fields: dict[str, str]
) -> None:
    """The app fields steer only an ``app_chat`` intake: under any other target the same text and app fields reach
    the chat that target names, untouched."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)

    response = _intake(
        app.test_client(),
        message=_ASK,
        app="docs",
        app_display_name="Docs",
        is_delivery_awaited=True,
        **target_fields,
    )

    assert response.status_code == 200, response.get_json()
    assert messenger.sent == [(_MAIN_ID, _ASK)]


def test_an_app_ask_for_a_chat_about_the_app_still_being_created_is_held_for_it(tmp_path: Path) -> None:
    """A second ask while the first one's chat is still being created waits for that chat rather than going
    elsewhere: it is kept for the agent the create lands as, as any send to a chat being created is, and nothing is
    delivered yet."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    manager = state_of(app).agent_manager
    seed_creating_chat(manager, ChatId(_DOCS_CHAT_ID), "Docs Chat", labels={"app_chat": "docs"})
    client = app.test_client()

    response = _ask_about_docs(client)

    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"path": f"/?chat={_DOCS_CHAT_ID}"}
    creating = manager.get_provisional_chat(_DOCS_CHAT_ID)
    assert creating is not None and creating.phase is ProvisionalChatPhase.CREATING
    assert [held.text for held in creating.held_sends] == [_ASK]
    assert messenger.sent == []


def test_an_app_ask_with_no_chat_about_the_app_creates_it_with_the_ask_as_its_first_message(
    tmp_path: Path, signed_in_account: str
) -> None:
    """With an account signed in and no chat about the app, the ask makes it: titled and labelled as the window's
    button would make it, with the ask, as the shell wrote it, as the first message its create delivers, attributed
    to the person who pressed and raising the bubble a new chat's first message is due."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    state = state_of(app)
    manager = state.agent_manager
    shell = _fake_shell_of(app)

    response = _ask_about_docs(app.test_client())
    visitors = app.test_client().post(
        "/api/chats/intake",
        json={"message": _ASK, "target": "app_chat", "app": "notes", "app_display_name": "Notes"},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 200, response.get_json()
    path = response.get_json()["path"]
    assert "intake" not in path
    created = manager.get_provisional_chat(_chat_id_of(path))
    assert created is not None
    assert (created.name, created.labels, created.message, created.account_id, created.phase) == (
        "Docs Chat",
        {"app_chat": "docs"},
        _ASK,
        signed_in_account,
        ProvisionalChatPhase.CREATING,
    )
    # Nothing went through the send path: the create delivers the first message itself.
    assert messenger.sent == []
    assert visitors.status_code == 200, visitors.get_json()
    visitors_chat_id = _chat_id_of(visitors.get_json()["path"])
    visitors_chat = manager.get_provisional_chat(visitors_chat_id)
    assert visitors_chat is not None
    # An ask runs the assist command, which a chat never prefixes with its sender, so who pressed it is in the
    # annotation alone.
    assert (visitors_chat.name, visitors_chat.message) == ("Notes Chat", _ASK)
    (annotation,) = state.authors.annotations(ChatId(visitors_chat_id))
    assert (str(annotation.author), annotation.text_sha256) == (_VISITOR_KEY, text_sha256(_ASK))
    wait_until_true(lambda: len(shell.bubbles) == 1, 10.0, "the visitor's first message's bubble to reach the shell")
    assert [(str(bubble.speaker), bubble.chat_id, bubble.chat_title, bubble.text) for bubble in shell.bubbles] == [
        (_VISITOR_KEY, visitors_chat_id, "Notes Chat", _ASK)
    ]


def _a_room_named_for_docs(manager: AgentManager) -> None:
    seed_agent_state(manager, _DOCS_CHAT_ID, name="Docs-Chat", harness=HarnessType.ROOM, labels={"app_chat": "docs"})


def _a_docs_chat_awaiting_its_first_send(manager: AgentManager) -> None:
    manager.mint_awaiting_chat("", name="Docs Chat", labels={"app_chat": "docs"})


def _a_docs_chat_whose_create_failed(manager: AgentManager) -> None:
    seed_failed_chat(manager, ChatId(_DOCS_CHAT_ID), "Docs Chat", labels={"app_chat": "docs"})


@pytest.mark.parametrize(
    "seed_the_docs_chat",
    [
        pytest.param(_a_room_named_for_docs, id="a-room"),
        pytest.param(_a_docs_chat_awaiting_its_first_send, id="awaiting-its-first-send"),
        pytest.param(_a_docs_chat_whose_create_failed, id="its-create-failed"),
    ],
)
def test_an_app_ask_goes_to_the_main_chat_when_the_chat_about_the_app_cannot_take_it(
    tmp_path: Path, signed_in_account: str, seed_the_docs_chat: Callable[[AgentManager], None]
) -> None:
    """A chat about the app that is a room, or is not an agent and is not becoming one, is left as it is: the ask
    follows the ``main_chat`` rules instead, its text untouched (the shell's lead names the app for the main chat),
    and no second chat about the app is made beside it."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    manager = state_of(app).agent_manager
    seed_the_docs_chat(manager)
    provisional_before = manager.get_provisional_chats()
    chat_count = len(manager.get_chat_snapshots())

    response = _ask_about_docs(app.test_client())

    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"path": f"/?chat={_MAIN_ID}"}
    assert messenger.sent == [(_MAIN_ID, _ASK)]
    assert manager.get_provisional_chats() == provisional_before
    assert len(manager.get_chat_snapshots()) == chat_count


def test_an_app_ask_with_nothing_signed_in_goes_to_the_main_chat_and_makes_no_chat(tmp_path: Path) -> None:
    """No account can run a chat about the app, so none is minted to wait for one: the main chat takes the ask."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    manager = state_of(app).agent_manager

    response = _ask_about_docs(app.test_client())

    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"path": f"/?chat={_MAIN_ID}"}
    assert messenger.sent == [(_MAIN_ID, _ASK)]
    assert manager.get_provisional_chats() == []


def test_an_app_ask_whose_chat_cannot_be_created_goes_to_the_main_chat(tmp_path: Path, signed_in_account: str) -> None:
    """A create the manager refuses (here the app's chat title is another agent's true name, under a title of its
    own) is not the ask's failure: the main chat takes it."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    manager = state_of(app).agent_manager
    seed_agent_state(manager, _DOCS_CHAT_ID, name="Docs-Chat", labels={"display_name": "Release notes"})

    response = _ask_about_docs(app.test_client())

    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"path": f"/?chat={_MAIN_ID}"}
    assert messenger.sent == [(_MAIN_ID, _ASK)]
    assert manager.get_provisional_chats() == []


def test_an_app_ask_to_be_drafted_with_no_chat_about_the_app_is_held_for_the_main_chat(
    tmp_path: Path, signed_in_account: str
) -> None:
    """A chat is created by its first message, which a draft is not: with no chat about the app to draft into, the
    draft is held for the main chat's composer and no chat is made."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    manager = state_of(app).agent_manager
    client = app.test_client()

    response = _ask_about_docs(client, is_draft="true")

    assert response.status_code == 200, response.get_json()
    path = response.get_json()["path"]
    assert _chat_id_of(path) == _MAIN_ID
    applied = client.post(f"/api/chats/intakes/{_token_of(path)}/apply", json={})
    assert applied.get_json()["composer_text"] == _ASK
    assert messenger.sent == []
    assert manager.get_provisional_chats() == []


def test_an_app_ask_with_no_chat_at_all_and_nothing_signed_in_is_the_first_message_of_the_chat_it_awaits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``main_chat`` rules with no chat to fall back to mint one awaiting its first send, which takes the ask,
    untouched, as its first message, and is not labelled as the chat about the app."""
    manager, client = _signed_out_app(tmp_path, monkeypatch)

    response = _ask_about_docs(client)

    assert response.status_code == 200, response.get_json()
    path = response.get_json()["path"]
    awaiting = manager.get_provisional_chat(_chat_id_of(path))
    assert awaiting is not None
    assert (awaiting.phase, awaiting.labels) == (ProvisionalChatPhase.AWAITING_FIRST_SEND, {})
    applied = client.post(f"/api/chats/intakes/{_token_of(path)}/apply", json={}).get_json()
    assert (applied["composer_text"], applied["first_message"]) == (None, _ASK)


def test_an_app_ask_that_names_no_app_or_no_display_name_is_refused(tmp_path: Path) -> None:
    messenger = RecordingMngrMessenger()
    client = _peopled_app(tmp_path, messenger).test_client()

    without_a_display_name = _intake(client, message=_ASK, target="app_chat", app="docs")
    without_an_app = _intake(client, message=_ASK, target="app_chat", app_display_name="Docs")

    assert (without_a_display_name.status_code, without_an_app.status_code) == (400, 400)
    assert messenger.sent == []
    # The same ask with both is taken, so the refusals are about the missing names alone.
    assert _ask_about_docs(client).status_code == 200


def test_a_new_agent_chats_first_message_raises_a_bubble_as_the_create_is_accepted(tmp_path: Path) -> None:
    """The first send of an awaiting chat and the launcher's send into a new chat hand the message to the create
    rather than the send path, so the create route raises the bubble itself (the multiplayer spec, section 6.5),
    under the chat's minted title and the sender the request vouched for; an empty message raises none."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger())
    state = state_of(app)
    shell = _fake_shell_of(app)
    created = CreatedChat(
        chat_id=ChatId("agent-00000000000000000000000000000044"), name="Chat-2", display_name="Chat 2"
    )

    visitor = parse_identity_header(_VISITOR.model_dump_json(exclude_none=True))

    _bubble_new_chats_first_message(state, created, "", visitor, "m-none")
    _bubble_new_chats_first_message(state, created, "a script's words", _VISITOR, "m-script")
    _bubble_new_chats_first_message(state, created, "first words", visitor, "m-first")

    wait_until_true(lambda: len(shell.bubbles) == 1, 10.0, "the first message's bubble to reach the shell")
    assert [
        (str(bubble.speaker), bubble.chat_id, bubble.chat_title, bubble.text, bubble.message_id, bubble.mentions)
        for bubble in shell.bubbles
    ] == [("user:user-bob-4471", str(created.chat_id), "Chat 2", "first words", "m-first", ())]


def test_a_secondary_chat_feeds_no_tray_and_makes_no_lounge(tmp_path: Path) -> None:
    """A secondary chat's sends and chats are a preview's (the multiplayer spec, section 11): a send raises no bubble,
    the chat list is never reported, and the ``lounge`` intake target answers 403 rather than making a room."""
    app = _peopled_app(tmp_path, RecordingMngrMessenger(), is_secondary=True)
    client = app.test_client()
    shell = _fake_shell_of(app)

    sent = client.post(
        f"/api/chats/{_LOUNGE_ID}/message",
        json={"message": "@Josh look at this", "message_id": "m-1"},
        headers=_identity_header(_VISITOR),
    )
    refused = _intake(client, message="@Bob ", target="lounge", is_draft="true")

    assert sent.status_code == 200
    assert refused.status_code == 403
    assert shell.bubbles == [] and shell.chats_activity == []


def test_a_first_message_is_attributed_for_the_kind_of_chat_it_starts(tmp_path: Path) -> None:
    """The create route attributes the first message the way the send route does (the multiplayer spec, section
    5.1): a room's words ride bare, since a room records the author from the annotation alone, while an agent
    chat's are prefixed; the owner's page send is annotated and never prefixed, and a sender no proxy vouched for
    (an in-container caller reading as the owner) gets no annotation."""
    state = state_of(_peopled_app(tmp_path, RecordingMngrMessenger()))
    visitor = parse_identity_header(_VISITOR.model_dump_json(exclude_none=True))

    room_words = _attributed_send(state, "first words", "m-first", visitor, is_prefixed=False, removals=None)
    agent_words = _attributed_send(state, "first words", "m-agent", visitor, is_prefixed=True, removals=None)
    script_words = _attributed_send(state, "the owner's own", "m-script", _JOSH, is_prefixed=True, removals=None)
    owner_words = _attributed_send(
        state,
        "the owner's page",
        "m-owner",
        parse_identity_header(_JOSH.model_dump_json()),
        is_prefixed=True,
        removals=None,
    )

    assert (room_words.delivered_text, agent_words.delivered_text) == ("first words", "[from: Bob] first words")
    assert (script_words.delivered_text, script_words.annotation) == ("the owner's own", None)
    assert owner_words.delivered_text == "the owner's page"
    assert room_words.annotation is not None and agent_words.annotation is not None
    assert (str(room_words.annotation.author), room_words.annotation.display_name) == ("user:user-bob-4471", "Bob")
    assert room_words.annotation.text_sha256 == text_sha256("first words")
    assert agent_words.annotation.text_sha256 == text_sha256("[from: Bob] first words")
    assert owner_words.annotation is not None and str(owner_words.annotation.author) == "user:user-josh-0001"


def test_a_rooms_first_message_acts_on_its_mentions_once_the_room_has_it(tmp_path: Path) -> None:
    """A room launched from the chooser with ``@agent`` in its first message: the message lands by the create's
    own thread, so the hook the create route hands the manager is what sends the agent the message, as the
    visitor who typed it, and marks the room as waiting on the main chat."""
    messenger = RecordingMngrMessenger()
    app = _peopled_app(tmp_path, messenger)
    state = state_of(app)
    with app.app_context():
        hook = _room_first_message_hook(
            state,
            "@agent is the build green?",
            parse_identity_header(_VISITOR.model_dump_json(exclude_none=True)),
            app.app_context(),
        )

    hook(ChatId(_LOUNGE_ID), "m-first")

    wait_until_true(lambda: len(messenger.sent) == 1, 10.0, "the mention to reach the main chat")
    assert messenger.sent == [(_MAIN_ID, author_prefix("Bob", "Lounge") + "@agent is the build green?")]
    lounge = state.agent_manager.get_chat_snapshot(_LOUNGE_ID)
    assert lounge is not None and lounge.awaiting_chat_ids == (ChatId(_MAIN_ID),)
    annotations = state.authors.annotations(ChatId(_MAIN_ID))
    assert [(str(annotation.author), annotation.message_id) for annotation in annotations] == [
        ("user:user-bob-4471", "m-first")
    ]


def _create_line_of(log_path: Path) -> str:
    return next(line for line in log_path.read_text().splitlines() if line.startswith("create "))


def test_a_visitors_create_with_a_message_hands_the_agent_the_prefix_and_annotates_the_chat(
    tmp_path: Path, signed_in_account: str
) -> None:
    """An agent chat's first message rides ``mngr create --message`` (the multiplayer spec, section 5.1): the
    visitor's words reach the agent prefixed, and the chat's annotations name the visitor under the message's id
    before its turn lands."""
    app, log_path = _recording_app(tmp_path)
    client = app.test_client()

    response = client.post(
        "/api/chats/create",
        json={"account_id": signed_in_account, "message": "please deploy"},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 201, response.get_data(as_text=True)
    chat_id = ChatId(response.get_json()["chat_id"])
    (annotation,) = state_of(app).authors.annotations(chat_id)
    assert (str(annotation.author), annotation.display_name) == ("user:user-bob-4471", "bob")
    assert annotation.text_sha256 == text_sha256("[from: bob] please deploy")
    wait_until_true(lambda: log_path.exists() and "create " in log_path.read_text(), 10.0, "the create to run")
    assert "--message [from: bob] please deploy" in _create_line_of(log_path)


def test_a_visitors_switch_message_is_attributed_for_the_harness_the_chat_moves_to(tmp_path: Path) -> None:
    """The confirming message of a switch is the next agent's first (section 5.1): a switch to a room holds the
    visitor's bare words (a room reads no prefix), annotated as theirs, and the held-send listing shows them under
    the visitor from the first push that tells the pages of the switch."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first = f"agent-{uuid4().hex}"
    # Stopped, so the switch has nothing to drain off it.
    _register_agent(app, first, "Chat-1", "STOPPED")
    pushes = state_of(app).agent_manager.broadcaster.register()

    response = client.post(
        f"/api/chats/{first}/handoff",
        json={"kind": "room", "message": "let's make this a room", "message_id": "m-switch"},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 202, response.get_data(as_text=True)
    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    assert (record.handoff.trigger_text, record.handoff.target_harness) == ("let's make this a room", HarnessType.ROOM)
    (annotation,) = state_of(app).authors.annotations(ChatId(first))
    assert (annotation.message_id, str(annotation.author)) == ("m-switch", "user:user-bob-4471")
    assert annotation.text_sha256 == text_sha256("let's make this a room")
    listed = [chat for chat in client.get("/api/chats").get_json()["chats"] if chat["chat_id"] == first]
    assert [held["text"] for held in listed[0]["handoff"]["held_sends"]] == ["let's make this a room"]
    first_switch_push = next(
        chat
        for push in drain_pushes(pushes)
        if push["type"] == "chats_updated"
        for chat in push["chats"]
        if chat["chat_id"] == first and chat["handoff"] is not None
    )
    assert [(held["author"], held["author_name"]) for held in first_switch_push["handoff"]["held_sends"]] == [
        (_VISITOR_KEY, "bob")
    ]


def test_a_switch_the_manager_refuses_annotates_nothing(tmp_path: Path) -> None:
    """The annotation follows the switch's validation, as a send's follows its chat's (section 5.1): a room asked
    to become a room again is refused, and the message that would have confirmed it is nobody's record."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    room = f"agent-{uuid4().hex}"
    seed_agent_state(state_of(app).agent_manager, room, name="Lounge", state="STOPPED", harness=HarnessType.ROOM)

    response = client.post(
        f"/api/chats/{room}/handoff",
        json={"kind": "room", "message": "again?", "message_id": "m-refused"},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert state_of(app).authors.annotations(ChatId(room)) == ()


def test_a_visitors_send_held_into_a_chat_converging_to_a_room_lands_unprefixed(tmp_path: Path) -> None:
    """A send held while the chat converges is attributed for the harness it will land on (section 5.1): a room
    reads no prefix, so the held text is the words alone, which the hash join still names the visitor's."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    first, _successor = _converging_claude_chat(app, tmp_path, HandoffPhase.SUMMARIZING)
    manager: AgentManager = state_of(app).agent_manager
    record = manager._chat_record_store.read(ChatId(first))
    assert record is not None and record.handoff is not None
    to_room = record.handoff.model_copy_update(
        to_update(record.handoff.field_ref().target_harness, HarnessType.ROOM),
        to_update(record.handoff.field_ref().target_account_id, ""),
        to_update(record.handoff.field_ref().target_lane, ""),
    )
    manager._chat_record_store.write(record.with_converging(to_room))
    manager.refresh_chat_records()

    held = client.post(
        f"/api/chats/{first}/message",
        json={"message": "and this", "message_id": "m-2"},
        headers=_identity_header(_VISITOR),
    )

    assert held.status_code == 202
    after = manager._chat_record_store.read(ChatId(first))
    assert after is not None and after.handoff is not None
    assert [held_send.text for held_send in after.handoff.held_sends] == ["Carry on in Codex", "and this"]
    (annotation,) = state_of(app).authors.annotations(ChatId(first))
    assert annotation.text_sha256 == text_sha256("and this")


def test_a_seeded_chat_launched_as_a_room_with_a_message_appends_the_words_alone_as_the_visitors(
    tmp_path: Path,
) -> None:
    """A seeded awaiting chat launched as a room with its first words (section 7.3): the words are appended as
    a step of their own, with no seed context around them (the page shows the seed as the chat's earlier segment
    already), stamped with the visitor who typed them."""
    app, _log_path = _recording_app(tmp_path)
    client = app.test_client()
    seeded = _seeded_chat_id(state_of(app).agent_manager)

    response = client.post(
        "/api/chats/create",
        json={"chat_id": seeded, "kind": "room", "message": "hello everyone"},
        headers=_identity_header(_VISITOR),
    )

    assert response.status_code == 201, response.get_data(as_text=True)

    def room_turns() -> list[dict[str, Any]]:
        events = client.get(f"/api/chats/{seeded}/events").get_json()["events"]
        return [event for event in events if event.get("source") == "room"]

    wait_until_true(lambda: len(room_turns()) == 1, 15.0, "the room's first message to land")
    (turn,) = room_turns()
    (annotation,) = state_of(app).authors.annotations(ChatId(seeded))
    assert (turn["content"], turn["message_id"]) == ("hello everyone", annotation.message_id)
    assert (turn["author"], turn["author_name"]) == ("user:user-bob-4471", "bob")


_RECURRING_KEY: Final[str] = "routine:morning-digest"


def _recurrence_body(**overrides: Any) -> dict[str, Any]:
    """The body a routine posts for its chat's next recurrence, under a request id of its own."""
    body: dict[str, Any] = {
        "recipe": {"title": "Morning digest", "template": "automation", "labels": {"routine": "morning-digest"}},
        "opening_message": "Write today's digest",
        "request_id": uuid4().hex,
        "interrupt": False,
        "account": None,
        "adopt_chat_id": None,
    }
    body.update(overrides)
    return body


def _recurrence_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr_binary: str = "mngr",
    store: RecurringChatsStore | None = None,
    is_agent_list_known: bool = True,
    **build_arguments: Any,
) -> tuple[FlaskClient, AgentManager, RecurringChatsStore]:
    """The chat app over a manager that runs the stand-in ``mngr`` given and keeps the pointer file in memory, with
    mngr's agents read unless ``is_agent_list_known`` is off; with it, the manager and the store. An agent the
    stand-in creates with a first message takes it, as its transcript shows."""
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    recurring_chats_store = store if store is not None else InMemoryRecurringChatsStore()
    manager = AgentManager.build(
        WebSocketBroadcaster(),
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
        recurring_chats_store=recurring_chats_store,
        **build_arguments,
    )
    if is_agent_list_known:
        manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    capabilities = manager._handoff_capabilities
    assert capabilities is not None
    argv_log = tmp_path / "mngr-argv.log"
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader(turns_of_first_messages(argv_log, agent_info.id)),
            drain_to_composer=capabilities.drain_to_composer,
            deliver=capabilities.deliver,
        )
    )
    return client, manager, recurring_chats_store


def test_a_recurrence_call_from_a_program_in_the_workspace_answers_started_with_every_field_of_the_answer(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From loopback, under a loopback Host, with no identity header, the call is taken, and its answer carries every
    field a started answer has, the recurrence's id among them."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, mngr_binary)
    try:
        response = client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
    finally:
        manager.stop()

    assert response.status_code == 200, response.get_data(as_text=True)
    answer = response.get_json()
    chat_id = answer["chat_id"]
    assert answer == {
        "outcome": "started",
        "chat_id": chat_id,
        "agent_id": chat_id,
        "recurrence": 1,
        "recurrence_id": f"recurrence-{chat_id}",
        "is_chat_created": True,
        "is_busy_replaced": False,
        "opening_event_id": None,
        "name": "Morning-digest",
        "display_name": "Morning digest",
    }


_OWNERS_IDENTITY: Final[str] = json.dumps({"owner": True})
_VISITORS_IDENTITY: Final[str] = json.dumps({"owner": False, "user_id": "user-bob-4471", "email": "bob@example.com"})


@pytest.mark.parametrize("identity", [_OWNERS_IDENTITY, _VISITORS_IDENTITY])
def test_a_recurrence_call_carrying_an_identity_header_is_refused_and_starts_nothing(
    identity: str, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request a proxy stamped, the owner's own page's or a visitor's, is not a program's inside the workspace."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, store = _recurrence_client(tmp_path, monkeypatch, mngr_binary)
    try:
        response = client.post(
            f"/api/recurring-chats/{_RECURRING_KEY}/recurrences",
            json=_recurrence_body(),
            headers={IDENTITY_HEADER: identity},
        )
    finally:
        manager.stop()

    assert response.status_code == 403
    assert list(response.get_json()) == ["detail"]
    assert store.read().chats == {} and not argv_log.exists()


@pytest.mark.parametrize(("remote_address", "host"), [("10.0.0.7", "localhost"), ("127.0.0.1", "chat.example.com")])
def test_a_request_with_no_identity_header_is_a_programs_in_the_workspace_only_from_loopback_under_a_loopback_host(
    app: Flask, remote_address: str, host: str
) -> None:
    """The recurring chats' routes do not lean on the app-wide guard to check the peer and the Host."""
    with app.test_request_context("/", environ_base={"REMOTE_ADDR": remote_address}, headers={"Host": host}):
        refusal = require_program_in_the_workspace()

    assert refusal is not None and refusal.status_code == 403


def test_a_recurrence_call_before_mngrs_agents_are_read_is_answered_503_and_starts_nothing(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until mngr's agents are read every chat reads as gone, so a call naming a chat to take up would create one; the
    caller asks again."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, store = _recurrence_client(tmp_path, monkeypatch, mngr_binary, is_agent_list_known=False)
    try:
        response = client.post(
            f"/api/recurring-chats/{_RECURRING_KEY}/recurrences",
            json=_recurrence_body(adopt_chat_id=f"agent-{uuid4().hex}"),
        )
    finally:
        manager.stop()

    assert response.status_code == 503
    assert response.get_json()["kind"] == "chat_starting"
    assert store.read().chats == {} and not argv_log.exists()


def _store_with_a_first_call_in_flight() -> InMemoryRecurringChatsStore:
    """The pointer file as an earlier process left it, the key's first call in flight: every call for the key is
    refused until it is settled."""
    in_flight = RecurrenceCallInFlight(
        request_id="request-of-an-earlier-process",
        handoff_id=None,
        next_agent_id=f"agent-{uuid4().hex}",
        recipe=RecurrenceRecipe(title="Morning digest", template=CreateTemplate.AUTOMATION, labels={}),
        opening_message="Write today's digest",
        is_busy_replaced=False,
    )
    entry = RecurringChatEntry(
        chat_id=ChatId(in_flight.next_agent_id),
        recurrence=0,
        started_at=None,
        last_request=None,
        in_flight=in_flight,
        abandoned_requests=(),
    )
    return InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={RecurringChatKey(_RECURRING_KEY): entry})
    )


def test_a_refused_recurrence_call_is_answered_409_with_its_reason_and_a_failed_one_502(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal touched nothing and the caller may branch on its reason; a failure is mngr's or the harness's. The
    refusal is of a call that arrives while another call for the key is in flight."""
    holding_dir = tmp_path / "holding"
    holding_dir.mkdir()
    holding_mngr = write_scripted_mngr_binary(holding_dir)
    holding_mngr.hold("create", "create ")
    refusing_client, refusing_manager, _store = _recurrence_client(tmp_path, monkeypatch, holding_mngr.binary)
    call_in_flight = threading.Thread(
        target=lambda: refusing_client.application.test_client().post(
            f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body()
        )
    )
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("create", "create ")
    failing_client, failing_manager, _store = _recurrence_client(tmp_path, monkeypatch, mngr.binary)
    try:
        call_in_flight.start()
        wait_until_true(lambda: bool(holding_mngr.lines()), 5, "the call in flight's create")
        refused = refusing_client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
        failed = failing_client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
    finally:
        holding_mngr.release("create")
        call_in_flight.join(timeout=5)
        refusing_manager.stop()
        failing_manager.stop()

    assert refused.status_code == 409
    assert refused.get_json() == {
        "outcome": "refused",
        "reason": "converging",
        "detail": f"Another call is in flight for the recurring chat {_RECURRING_KEY}",
    }
    assert failed.status_code == 502
    assert sorted(failed.get_json()) == ["detail", "outcome"] and failed.get_json()["outcome"] == "failed"


class _KeyedIdleChat(FrozenModel):
    """A key's chat on its first recurrence, its one agent idle on a signed-in account, and the app around it."""

    client: FlaskClient = Field(description="The chat app")
    manager: AgentManager = Field(description="Its manager")
    store: InMemoryRecurringChatsStore = Field(description="The pointer file")
    records: InMemoryChatRecordStore = Field(description="The chats' records")
    chat_id: ChatId = Field(description="The chat, its one agent's id")

    model_config = {"arbitrary_types_allowed": True}


def _keyed_idle_chat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr_binary: str,
    account_id: str,
    abandoned_requests: tuple[str, ...] = (),
    **build_arguments: Any,
) -> _KeyedIdleChat:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    store = _store_pointing_at(chat_id, abandoned_requests=abandoned_requests)
    records = InMemoryChatRecordStore()
    client, manager, _store = _recurrence_client(
        tmp_path, monkeypatch, mngr_binary, store=store, chat_record_store=records, **build_arguments
    )
    seed_agent_state(manager, chat_id, name="Morning-digest", state="WAITING", labels={"account": account_id})
    return _KeyedIdleChat(client=client, manager=manager, store=store, records=records, chat_id=chat_id)


def test_a_recurrence_call_while_an_interrupt_restarts_the_chats_agent_is_refused_converging_and_touches_nothing(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An interrupt's restart and a recurrence exclude each other: the recurrence would rename the agent the restart
    is about aside and give the chat's name to its next agent while the restart runs. A call let through would end
    at the refused create."""
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("create", "create ")
    chat = _keyed_idle_chat(tmp_path, monkeypatch, mngr.binary, signed_in_account)
    restart_begun = threading.Event()
    restart_may_end = threading.Event()

    def held_restart(**_kwargs: Any) -> FinishedProcess:
        restart_begun.set()
        restart_may_end.wait(timeout=10)
        return _restart_ok()

    interrupt_statuses: list[int] = []
    interrupter = ObservableThread(
        target=lambda: interrupt_statuses.append(
            chat.client.application.test_client().post(f"/api/chats/{chat.chat_id}/interrupt").status_code
        ),
        name="interrupter",
    )
    pointer_file_before = chat.store.read()
    with patch("imbue.chat.server.run_local_command_modern_version", side_effect=held_restart):
        interrupter.start()
        try:
            assert restart_begun.wait(timeout=10)
            response = chat.client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
        finally:
            restart_may_end.set()
            interrupter.join(timeout=10)
            chat.manager.stop()

    assert response.get_json() == {
        "outcome": "refused",
        "reason": "converging",
        "detail": "The chat's agent is being restarted. Ask again once it is up.",
    }
    assert response.status_code == 409
    assert chat.store.read() == pointer_file_before
    assert chat.records.read(chat.chat_id) is None
    assert mngr.lines() == []
    assert interrupt_statuses == [200]


def test_a_recurrence_call_while_taking_the_cloud_connections_offer_restarts_the_chats_agent_is_refused_converging(
    signed_in_account: str, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Taking a card's offer of the account's cloud connections restarts the chat's agent, and that restart and a
    recurrence exclude each other as an interrupt's does. A call let through would end at the refused create."""
    monkeypatch.delenv("LATCHKEY_GATEWAY", raising=False)
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("create", "create ")
    chat = _keyed_idle_chat(tmp_path, monkeypatch, mngr.binary, signed_in_account, messenger=messenger)
    host_dir = get_host_dir()
    (host_dir / "env").write_text("ENABLE_CLAUDEAI_MCP_SERVERS=false\n")
    state_dir = agent_state_dir(host_dir, chat.chat_id)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "env").write_text(f"MNGR_HOST_DIR={host_dir}\n")
    (state_dir / CLAUDE_STARTUP_READY_MARKER.filename).touch()
    restart_begun = threading.Event()
    restart_may_end = threading.Event()

    def held_restart(**_kwargs: Any) -> FinishedProcess:
        restart_begun.set()
        restart_may_end.wait(timeout=10)
        return _restart_ok()

    enable_statuses: list[int] = []
    enabler = ObservableThread(
        target=lambda: enable_statuses.append(
            chat.client.application.test_client()
            .post(f"/api/chats/{chat.chat_id}/cloud-connections/enable", json={"request_id": "req-7"})
            .status_code
        ),
        name="enabler",
    )
    pointer_file_before = chat.store.read()
    with patch("imbue.chat.server.run_local_command_modern_version", side_effect=held_restart):
        enabler.start()
        try:
            assert restart_begun.wait(timeout=10)
            response = chat.client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
        finally:
            restart_may_end.set()
            enabler.join(timeout=10)
            chat.manager.stop()

    answer = response.get_json()
    assert (response.status_code, answer.get("outcome"), answer.get("reason")) == (409, "refused", "converging")
    assert chat.store.read() == pointer_file_before
    assert mngr.lines() == []
    assert enable_statuses == [200]


def test_taking_the_cloud_connections_offer_during_a_switch_is_refused_converging_and_leaves_everything_as_it_was(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restart the chat cannot take now is refused before anything is done: the connections stay off and the card's
    request stays with the gateway."""
    monkeypatch.setenv("LATCHKEY_GATEWAY", "http://gateway.invalid")
    monkeypatch.setenv("LATCHKEY_GATEWAY_PASSWORD", "secret")
    gateway_requests: list[httpx.Request] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        gateway_requests.append(request)
        return httpx.Response(200, json={})

    manager = AgentManager.build(
        WebSocketBroadcaster(), messenger=RecordingMngrMessenger(), chat_files_root=tmp_path / "chats"
    )
    manager.note_agent_list_known()
    client = create_application(
        build_test_state(
            agent_manager=manager, latchkey_http_client=httpx.Client(transport=httpx.MockTransport(gateway))
        )
    ).test_client()
    chat_id = ChatId(f"agent-{uuid4().hex}")
    seed_agent_state(manager, chat_id, name="Chat-1", labels={"account": signed_in_account})
    manager._chat_record_store.write(
        ChatRecord(
            chat_id=chat_id,
            agents=(make_chat_agent_entry(1, chat_id, is_archived=False),),
            handoff=make_chat_handoff_record(retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}"),
        )
    )
    manager.refresh_chat_records()
    host_dir = get_host_dir()
    (host_dir / "env").write_text("ENABLE_CLAUDEAI_MCP_SERVERS=false\n")
    state_dir = agent_state_dir(host_dir, chat_id)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "env").write_text(f"MNGR_HOST_DIR={host_dir}\n")
    try:
        with patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as restart:
            response = client.post(f"/api/chats/{chat_id}/cloud-connections/enable", json={"request_id": "req-7"})
    finally:
        manager.stop()

    assert (response.status_code, response.get_json()["phase"]) == (409, "summarizing")
    assert (host_dir / "env").read_text() == "ENABLE_CLAUDEAI_MCP_SERVERS=false\n"
    assert [request.method for request in gateway_requests] == []
    assert restart.call_args_list == []


def test_taking_the_cloud_connections_offer_on_a_previous_recurrences_card_turns_them_on_and_leaves_the_agent_alone(
    signed_in_account: str, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A card a previous recurrence's agent put up is a late answer: what the user enables is enabled, and the
    current recurrence's agent is neither restarted nor told on that card's account."""
    monkeypatch.delenv("LATCHKEY_GATEWAY", raising=False)
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _keyed_idle_chat(
        tmp_path, monkeypatch, mngr.binary, signed_in_account, abandoned_requests=("req-7",), messenger=messenger
    )
    host_dir = get_host_dir()
    (host_dir / "env").write_text("ENABLE_CLAUDEAI_MCP_SERVERS=false\n")
    state_dir = agent_state_dir(host_dir, chat.chat_id)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "env").write_text(f"MNGR_HOST_DIR={host_dir}\n")
    try:
        with patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as restart:
            response = chat.client.post(
                f"/api/chats/{chat.chat_id}/cloud-connections/enable", json={"request_id": "req-7"}
            )
    finally:
        chat.manager.stop()

    assert response.status_code == 200
    assert (host_dir / "env").read_text() == "ENABLE_CLAUDEAI_MCP_SERVERS=true\n"
    assert restart.call_args_list == []
    assert messenger.sent == []
    assert mngr.lines() == []


def test_a_recurrence_call_while_a_queue_flush_restarts_the_chats_agent_is_refused_converging_and_retires_nothing(
    signed_in_account: str, messenger: RecordingMngrMessenger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A queue flush restarts the chat's agent, and that restart and a recurrence exclude each other as an
    interrupt's does: the call is refused, so no agent is retired, and the one restart is of the chat's agent. A call
    let through would end at the refused create."""
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("create", "create ")
    chat = _keyed_idle_chat(tmp_path, monkeypatch, mngr.binary, signed_in_account, messenger=messenger)
    restart_begun = threading.Event()
    restart_may_end = threading.Event()
    restarted: list[list[str]] = []

    def held_restart(**kwargs: Any) -> FinishedProcess:
        restarted.append(list(kwargs["command"]))
        restart_begun.set()
        restart_may_end.wait(timeout=10)
        return _restart_ok()

    flush_statuses: list[int] = []
    flusher = ObservableThread(
        target=lambda: flush_statuses.append(
            chat.client.application.test_client().post(f"/api/chats/{chat.chat_id}/flush-queue").status_code
        ),
        name="flusher",
    )
    pointer_file_before = chat.store.read()
    with (
        patch.object(ChatAppState, "get_or_create_watcher", return_value=_fake_queue_watcher("queued text")),
        patch("imbue.chat.server.run_local_command_modern_version", side_effect=held_restart),
    ):
        flusher.start()
        try:
            assert restart_begun.wait(timeout=10)
            response = chat.client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
        finally:
            restart_may_end.set()
            flusher.join(timeout=10)
            chat.manager.stop()

    assert response.get_json() == {
        "outcome": "refused",
        "reason": "converging",
        "detail": "The chat's agent is being restarted. Ask again once it is up.",
    }
    assert response.status_code == 409
    assert chat.store.read() == pointer_file_before
    assert mngr.lines() == []
    assert restarted == [["mngr", "start", chat.chat_id, "--restart", "--no-resume"]]
    assert flush_statuses == [200]


@pytest.mark.parametrize(
    ("restart", "interrupt_status"),
    [
        (_restart_ok(), 200),
        (
            FinishedProcess(
                returncode=1, stdout="", stderr="mngr start failed", command=("mngr",), is_output_already_logged=False
            ),
            500,
        ),
        (OSError("mngr could not be run"), 500),
    ],
    ids=["restarted", "restart-failed", "restart-raised"],
)
def test_a_recurrence_call_once_an_interrupts_restart_has_ended_is_admitted(
    signed_in_account: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    restart: FinishedProcess | OSError,
    interrupt_status: int,
) -> None:
    """However the restart ended, it no longer holds the chat: the call goes ahead, here to the refused create."""
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("create", "create ")
    chat = _keyed_idle_chat(tmp_path, monkeypatch, mngr.binary, signed_in_account)
    try:
        with patch("imbue.chat.server.run_local_command_modern_version", side_effect=[restart]):
            interrupted = chat.client.post(f"/api/chats/{chat.chat_id}/interrupt")
        response = chat.client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
    finally:
        chat.manager.stop()

    assert interrupted.status_code == interrupt_status
    assert response.status_code == 502, response.get_data(as_text=True)
    assert response.get_json()["outcome"] == "failed"
    assert any(line.startswith("create ") for line in mngr.lines())


@pytest.mark.parametrize(
    "held_step",
    ["stop Morning-digest", "rename {chat_id} recurrence-swap-", "create ", "rename {chat_id} Morning-digest"],
    ids=["stop", "rename-aside", "create", "undos-rename-back"],
)
def test_an_interrupt_while_a_recurrence_replaces_the_chats_agent_is_refused_converging_and_restarts_nothing(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held_step: str
) -> None:
    """From its admission on, the replacement is the switch in flight on the chat's record, so an interrupt can
    never start the previous agent once the replacement has stopped it. The call here ends at the refused create
    and is undone."""
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("create", "create ")
    chat = _keyed_idle_chat(tmp_path, monkeypatch, mngr.binary, signed_in_account)
    held = held_step.format(chat_id=chat.chat_id)
    mngr.hold("step", held)
    call_statuses: list[int] = []
    caller = ObservableThread(
        target=lambda: call_statuses.append(
            chat.client.application.test_client()
            .post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
            .status_code
        ),
        name="recurrence-caller",
    )
    with patch("imbue.chat.server.run_local_command_modern_version", return_value=_restart_ok()) as run:
        caller.start()
        try:
            wait_until_true(lambda: any(held in line for line in mngr.lines()), 10, f"the call's {held!r}")
            interrupted = chat.client.post(f"/api/chats/{chat.chat_id}/interrupt")
        finally:
            mngr.release("step")
            caller.join(timeout=10)
            chat.manager.stop()

    assert interrupted.status_code == 409
    assert interrupted.get_json()["phase"] == "switching"
    run.assert_not_called()
    assert call_statuses == [502]


# The call's thread ends on the error, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_keys_first_call_whose_wait_raises_an_error_no_step_names_is_answered_500_and_leaves_no_chat(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat the call created is discarded and the key's entry removed, as for any create that fails. The error is
    the chat app's own, answered 500 as any is, and is not kept, so a repeat of the request creates the chat."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, store = _recurrence_client(tmp_path, monkeypatch, mngr_binary)
    is_failing = threading.Event()
    is_failing.set()

    def ensure_watcher(agent_info: AgentInfo) -> EventsReader:
        if is_failing.is_set():
            raise OSError("the agent's transcript cannot be opened")
        return EventsReader(turns_of_first_messages(argv_log, agent_info.id))

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=ensure_watcher,
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: SendOutcome.OK,
        )
    )
    body = _recurrence_body()
    try:
        failed = client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=body)
        entries_after_the_call = store.read().chats
        chats_after_the_call = manager.get_chat_snapshots()
        argv_after_the_call = argv_log.read_text().splitlines()
        is_failing.clear()
        repeated = client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=body)
    finally:
        manager.stop()

    assert failed.status_code == 500
    assert failed.get_json() == {"detail": "Internal server error: the agent's transcript cannot be opened"}
    assert entries_after_the_call == {}
    assert chats_after_the_call == []
    create_line, *after_the_create = argv_after_the_call
    create_argv = create_line.split()
    assert after_the_create == [f"destroy {create_argv[create_argv.index('--id') + 1]} --force"]
    assert repeated.status_code == 200, repeated.get_data(as_text=True)
    assert repeated.get_json()["is_chat_created"] is True


def _body_without(field: str) -> dict[str, Any]:
    body = _recurrence_body()
    del body[field]
    return body


_UNREADABLE_RECURRENCE_REQUESTS: Final[dict[str, tuple[str, str]]] = {
    "no request id": (_RECURRING_KEY, json.dumps(_body_without("request_id"))),
    "an empty title": (
        _RECURRING_KEY,
        json.dumps(_recurrence_body(recipe={"title": "", "template": "automation", "labels": {}})),
    ),
    "an unknown template": (
        _RECURRING_KEY,
        json.dumps(_recurrence_body(recipe={"title": "Morning digest", "template": "worker", "labels": {}})),
    ),
    "a label the chat app owns": (
        _RECURRING_KEY,
        json.dumps(
            _recurrence_body(
                recipe={"title": "Morning digest", "template": "automation", "labels": {"chat_id": "agent-1"}}
            )
        ),
    ),
    "a body that is not JSON": (_RECURRING_KEY, "Write today's digest"),
    "a key that does not fit": ("Routine:Morning-Digest", json.dumps(_recurrence_body())),
}


@pytest.mark.parametrize("case", sorted(_UNREADABLE_RECURRENCE_REQUESTS))
def test_a_recurrence_call_the_chat_app_cannot_read_is_answered_400_invalid_and_starts_nothing(
    case: str, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every answer names its outcome, a request the chat app cannot read included."""
    key, body = _UNREADABLE_RECURRENCE_REQUESTS[case]
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, store = _recurrence_client(tmp_path, monkeypatch, mngr_binary)
    try:
        response = client.post(f"/api/recurring-chats/{key}/recurrences", data=body, content_type="application/json")
    finally:
        manager.stop()

    assert response.status_code == 400
    answer = response.get_json()
    assert sorted(answer) == ["detail", "outcome"] and answer["outcome"] == "invalid"
    assert store.read().chats == {} and not argv_log.exists()


def test_the_body_the_routines_library_posts_with_no_account_is_taken_on_the_account_a_new_chat_gets(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The routines library sends no ``account`` key at all (``routines.chat_app.HttpChatApp.new_recurrence``): the
    route reads it as null, so the chat is created on the account any new chat gets."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, mngr_binary)
    body = {
        "recipe": {
            "title": "Morning digest",
            "template": "automation",
            "labels": {"routine": "morning-digest", "workspace": "ws-1"},
        },
        "opening_message": "Run the routine morning-digest",
        "request_id": uuid4().hex,
        "interrupt": True,
        "adopt_chat_id": None,
    }
    try:
        response = client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=body)
    finally:
        manager.stop()

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["outcome"] == "started"
    (create_line,) = argv_log.read_text().splitlines()
    assert f"--label account={signed_in_account}" in create_line


def test_the_messaging_scripts_recurrence_request_is_the_routes_path_and_body_key_for_key(app: Flask) -> None:
    """``message_chat.py --recurrence-key`` is standard-library only and carries its own copy of the route's path
    and body: every key it sends is one the route's model reads, as the value it sent."""
    request = message_chat.RecurrenceRequest(
        key=_RECURRING_KEY,
        title="Updates",
        template="automation",
        labels={"routine": "morning-digest"},
        opening_message="/update-self",
        request_id="request-7f3a",
        is_interrupting=True,
        account="acct-1",
        adopt_chat_id="agent-0123456789abcdef0123456789abcdef",
    )
    body = message_chat.recurrence_request_body(request)

    assert NewRecurrenceRequest.model_validate(body).model_dump(mode="json") == body
    adapter = app.url_map.bind("localhost")
    assert adapter.match(message_chat.recurrence_request_path(request.key), method="POST") == (
        "_new_recurrence_endpoint",
        {"key": _RECURRING_KEY},
    )


def test_a_recurrence_call_the_chat_apps_stop_cut_short_is_answered_503_for_its_caller_to_repeat(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the stop undid stores no answer, and the caller asks again once the chat app is
    back."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, store = _recurrence_client(tmp_path, monkeypatch, mngr_binary)
    manager.stop()

    response = client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())

    assert response.status_code == 503
    assert list(response.get_json()) == ["detail"]
    assert store.read().chats == {} and not argv_log.exists()


def test_a_recurrence_call_whose_chats_agent_the_chat_app_does_not_track_yet_is_answered_503_and_touches_nothing(
    signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh listing shows the chat's active agent, which the chat app's view does not have yet: the caller asks
    again, with the answer it gets before mngr's agents are read."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    chat_id = ChatId(f"agent-{uuid4().hex}")
    store = _store_pointing_at(chat_id)
    entry_before = store.read().chats[RecurringChatKey(_RECURRING_KEY)]
    client, manager, _store = _recurrence_client(
        tmp_path, monkeypatch, mngr_binary, store=store, agent_lister=lambda: [_listed_agent(chat_id, tmp_path)]
    )
    try:
        response = client.post(f"/api/recurring-chats/{_RECURRING_KEY}/recurrences", json=_recurrence_body())
    finally:
        manager.stop()

    assert response.status_code == 503, response.get_data(as_text=True)
    assert list(response.get_json()) == ["detail"]
    assert store.read().chats[RecurringChatKey(_RECURRING_KEY)] == entry_before and not argv_log.exists()


class _RecurringChatOfThreeAgents(FrozenModel):
    """A key's chat on its second recurrence, as the app around it sees it: its first agent began recurrence 1, its
    second began recurrence 2, and its third, which an older build made inside recurrence 2, carries no id."""

    client: FlaskClient = Field(description="The chat app")
    manager: AgentManager = Field(description="Its manager")
    store: InMemoryRecurringChatsStore = Field(description="The pointer file")
    chat_id: ChatId = Field(description="The chat, its first agent's id")
    agent_ids: tuple[str, str, str] = Field(description="The chat's agents, in order")

    model_config = {"arbitrary_types_allowed": True}


def _key_on_a_chat_of_three_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **build_arguments: Any
) -> _RecurringChatOfThreeAgents:
    first, second, third = (f"agent-{uuid4().hex}" for _ in range(3))
    chat_id = ChatId(first)
    records = InMemoryChatRecordStore()
    records.write(
        ChatRecord(
            chat_id=chat_id,
            agents=(
                make_chat_agent_entry(1, first, is_archived=True),
                make_chat_agent_entry(2, second, is_archived=True),
                make_chat_agent_entry(3, third, is_archived=False),
            ),
        )
    )
    entry = RecurringChatEntry(
        chat_id=chat_id,
        recurrence=2,
        started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        last_request=None,
        in_flight=None,
        abandoned_requests=(),
    )
    store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={RecurringChatKey(_RECURRING_KEY): entry})
    )
    client, manager, _store = _recurrence_client(
        tmp_path, monkeypatch, store=store, chat_record_store=records, **build_arguments
    )
    for agent_id, labels in (
        (first, {RECURRENCE_ID_LABEL_KEY: f"recurrence-{first}", RECURRENCE_SEQ_LABEL_KEY: "1"}),
        (second, {RECURRENCE_ID_LABEL_KEY: f"recurrence-{second}", RECURRENCE_SEQ_LABEL_KEY: "2"}),
        (third, {}),
    ):
        seed_agent_state(manager, agent_id, name=f"Morning-digest-{agent_id[-4:]}", labels=labels)
    return _RecurringChatOfThreeAgents(
        client=client, manager=manager, store=store, chat_id=chat_id, agent_ids=(first, second, third)
    )


def test_a_recurring_chat_is_answered_with_its_current_recurrence_and_the_id_its_agents_carry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The id is carried forward through the chat's agents, so an agent with none belongs to the recurrence of the
    agent before it."""
    chat = _key_on_a_chat_of_three_agents(tmp_path, monkeypatch)
    try:
        response = chat.client.get(f"/api/recurring-chats/{_RECURRING_KEY}")
    finally:
        chat.manager.stop()

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json() == {
        "chat_id": chat.chat_id,
        "recurrence": 2,
        "recurrence_id": f"recurrence-{chat.agent_ids[1]}",
    }


@pytest.mark.parametrize("is_first_call_in_flight", [False, True])
def test_a_key_whose_first_recurrence_has_not_started_is_answered_404(
    is_first_call_in_flight: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key no call has been made for, and a key whose first call is still creating its chat."""
    store = _store_with_a_first_call_in_flight() if is_first_call_in_flight else InMemoryRecurringChatsStore()
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=store)
    try:
        response = client.get(f"/api/recurring-chats/{_RECURRING_KEY}")
    finally:
        manager.stop()

    assert response.status_code == 404
    assert list(response.get_json()) == ["detail"]


def test_a_chat_taken_up_on_its_first_recurrence_whose_agent_carries_no_id_is_answered_the_chats_first_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A routine's agent made before the operation carries no recurrence id, and a chat with none carried is on its
    first recurrence, whose id is ``recurrence-<chat id>``."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    entry = RecurringChatEntry(
        chat_id=chat_id,
        recurrence=1,
        started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        last_request=None,
        in_flight=None,
        abandoned_requests=(),
    )
    store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={RecurringChatKey(_RECURRING_KEY): entry})
    )
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=store)
    seed_agent_state(manager, chat_id, name="morning-digest", labels={"routine": "morning-digest"})
    try:
        response = client.get(f"/api/recurring-chats/{_RECURRING_KEY}")
    finally:
        manager.stop()

    assert response.get_json() == {"chat_id": chat_id, "recurrence": 1, "recurrence_id": f"recurrence-{chat_id}"}


def _store_pointing_at(
    chat_id: ChatId, recurrence: int = 1, abandoned_requests: tuple[str, ...] = ()
) -> InMemoryRecurringChatsStore:
    """The pointer file with the key's entry on the chat, its last call finished, with the requests an earlier
    recurrence left pending."""
    entry = RecurringChatEntry(
        chat_id=chat_id,
        recurrence=recurrence,
        started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        last_request=None,
        in_flight=None,
        abandoned_requests=abandoned_requests,
    )
    return InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={RecurringChatKey(_RECURRING_KEY): entry})
    )


def _listed_agent(agent_id: str, tmp_path: Path, labels: Mapping[str, str] | None = None) -> AgentInfo:
    """An agent as a fresh ``mngr list`` reports it."""
    return AgentInfo(
        id=agent_id,
        name=f"agent-{agent_id[-4:]}",
        state="STOPPED",
        agent_state_dir=tmp_path / "agents" / agent_id,
        claude_config_dir=tmp_path / "claude_config",
        labels=dict(labels) if labels is not None else {},
    )


@pytest.mark.parametrize("listed", ["no agent of the chat", "another agent of the chat", "the agent the chat runs on"])
def test_a_key_whose_chat_is_gone_is_answered_404_and_dropped_once_a_fresh_listing_confirms_it(
    listed: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat whose agents were destroyed with mngr directly is one the chat app no longer lists. A fresh listing that
    does not show the agent the chat runs on confirms the chat is gone for the key, whatever other agents of it are
    listed: a recurring chat keeps no settings of its own. One that shows it says the chat app is behind."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    listings = {
        "no agent of the chat": [],
        "another agent of the chat": [_listed_agent(f"agent-{uuid4().hex}", tmp_path, labels={"chat_id": chat_id})],
        "the agent the chat runs on": [_listed_agent(chat_id, tmp_path)],
    }
    client, manager, store = _recurrence_client(
        tmp_path, monkeypatch, store=_store_pointing_at(chat_id), agent_lister=lambda: listings[listed]
    )
    try:
        response = client.get(f"/api/recurring-chats/{_RECURRING_KEY}")
    finally:
        manager.stop()

    if listed == "the agent the chat runs on":
        assert response.status_code == 200
        assert RecurringChatKey(_RECURRING_KEY) in store.read().chats
    else:
        assert response.status_code == 404
        assert list(response.get_json()) == ["detail"]
        assert store.read().chats == {}


@pytest.mark.parametrize("has_entry", [True, False])
def test_removing_a_key_answers_200_whether_or_not_it_had_an_entry_and_its_chat_stays_an_ordinary_chat(
    has_entry: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's recurrences stay readable, and it is listed as any chat is."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    store = _store_pointing_at(chat_id) if has_entry else InMemoryRecurringChatsStore()
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=store)
    seed_agent_state(manager, chat_id, name="Morning-digest", labels={"display_name": "Morning digest"})
    try:
        response = client.delete(f"/api/recurring-chats/{_RECURRING_KEY}")
        chat_ids = [chat.chat_id for chat in manager.get_chat_snapshots()]
    finally:
        manager.stop()

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json() == {}
    assert store.read().chats == {} and chat_ids == [chat_id]


def test_removing_a_key_whose_chats_active_agent_is_gone_answers_200_and_leaves_the_old_chat_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat is gone for the key though mngr lists its archived agent, and removing the key drops the entry and
    touches neither the chat's record nor any agent."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    archived_id, gone_id = (f"agent-{uuid4().hex}" for _ in range(2))
    chat_id = ChatId(archived_id)
    records = InMemoryChatRecordStore()
    record = ChatRecord(
        chat_id=chat_id,
        agents=(
            make_chat_agent_entry(1, archived_id, is_archived=True),
            make_chat_agent_entry(2, gone_id, is_archived=False),
        ),
    )
    records.write(record)
    client, manager, store = _recurrence_client(
        tmp_path,
        monkeypatch,
        mngr_binary,
        store=_store_pointing_at(chat_id, recurrence=2),
        chat_record_store=records,
        agent_lister=lambda: [_listed_agent(archived_id, tmp_path)],
    )
    seed_agent_state(manager, archived_id, name=f"archived-1-Morning-digest-{archived_id}")
    try:
        response = client.delete(f"/api/recurring-chats/{_RECURRING_KEY}")
    finally:
        manager.stop()

    assert response.status_code == 200, response.get_data(as_text=True)
    assert store.read().chats == {}
    assert records.read(chat_id) == record
    assert not argv_log.exists()


def test_removing_a_key_whose_call_is_in_flight_is_answered_409_converging_and_keeps_the_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier process's call in flight, which no call of this one runs, holds the key too."""
    store = _store_with_a_first_call_in_flight()
    entry_before = store.read().chats[RecurringChatKey(_RECURRING_KEY)]
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=store)
    try:
        response = client.delete(f"/api/recurring-chats/{_RECURRING_KEY}")
    finally:
        manager.stop()

    assert response.status_code == 409
    assert response.get_json() == {
        "outcome": "refused",
        "reason": "converging",
        "detail": f"A call is in flight for the recurring chat {_RECURRING_KEY}",
    }
    assert store.read().chats[RecurringChatKey(_RECURRING_KEY)] == entry_before


@pytest.mark.parametrize("method", ["GET", "DELETE"])
@pytest.mark.parametrize("identity", [_OWNERS_IDENTITY, _VISITORS_IDENTITY])
def test_reading_or_removing_a_key_with_an_identity_header_is_refused_and_touches_nothing(
    method: str, identity: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The three routes admit only a program inside the workspace."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    store = _store_pointing_at(chat_id)
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=store)
    seed_agent_state(manager, chat_id, name="Morning-digest")
    try:
        response = client.open(
            f"/api/recurring-chats/{_RECURRING_KEY}", method=method, headers={IDENTITY_HEADER: identity}
        )
    finally:
        manager.stop()

    assert response.status_code == 403
    assert list(response.get_json()) == ["detail"]
    assert RecurringChatKey(_RECURRING_KEY) in store.read().chats


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_reading_or_removing_a_key_before_mngrs_agents_are_read_is_answered_503_and_touches_nothing(
    method: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until mngr's agents are read every chat reads as gone, which ``GET`` would answer and drop."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    store = _store_pointing_at(chat_id)
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=store, is_agent_list_known=False)
    try:
        response = client.open(f"/api/recurring-chats/{_RECURRING_KEY}", method=method)
    finally:
        manager.stop()

    assert response.status_code == 503
    assert response.get_json()["kind"] == "chat_starting"
    assert RecurringChatKey(_RECURRING_KEY) in store.read().chats


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_reading_or_removing_a_key_that_does_not_fit_is_answered_400_invalid(
    method: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key that does not fit is a request the chat app cannot read."""
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch)
    try:
        response = client.open("/api/recurring-chats/Routine:Morning-Digest", method=method)
    finally:
        manager.stop()

    assert response.status_code == 400
    answer = response.get_json()
    assert sorted(answer) == ["detail", "outcome"] and answer["outcome"] == "invalid"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", f"/api/recurring-chats/{_RECURRING_KEY}/recurrences"),
        ("GET", f"/api/recurring-chats/{_RECURRING_KEY}"),
        ("DELETE", f"/api/recurring-chats/{_RECURRING_KEY}"),
    ],
)
def test_a_secondary_chat_app_refuses_every_recurring_chats_route_unavailable_and_touches_nothing(
    method: str, path: str, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview of the chat app acts on no chat of the live workspace."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    store = _store_pointing_at(chat_id)
    entry_before = store.read().chats[RecurringChatKey(_RECURRING_KEY)]
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, mngr_binary, store=store, is_secondary=True)
    seed_agent_state(manager, chat_id, name="Morning-digest")
    try:
        response = client.open(path, method=method, json=_recurrence_body() if method == "POST" else None)
    finally:
        manager.stop()

    assert response.status_code == 409, response.get_data(as_text=True)
    answer = response.get_json()
    assert (answer["outcome"], answer["reason"]) == ("refused", "unavailable")
    assert store.read().chats == {RecurringChatKey(_RECURRING_KEY): entry_before} and not argv_log.exists()


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_reading_or_removing_a_key_in_a_pointer_file_the_chat_app_cannot_read_is_refused_unavailable(
    method: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file this build cannot read is neither read nor written."""
    path = tmp_path / "recurring_chats.json"
    path.write_text("{not json")
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=FileRecurringChatsStore(path=path))
    try:
        response = client.open(f"/api/recurring-chats/{_RECURRING_KEY}", method=method)
    finally:
        manager.stop()

    assert response.status_code == 409, response.get_data(as_text=True)
    answer = response.get_json()
    assert (answer["outcome"], answer["reason"]) == ("refused", "unavailable")
    assert path.read_text() == "{not json"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", f"/api/recurring-chats/{_RECURRING_KEY}/recurrences"),
        ("GET", f"/api/recurring-chats/{_RECURRING_KEY}"),
        ("DELETE", f"/api/recurring-chats/{_RECURRING_KEY}"),
    ],
)
def test_a_key_whose_entry_cannot_be_written_away_is_refused_unavailable_and_kept(
    method: str, path: str, signed_in_account: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing the key, or dropping the entry of a chat that is gone, is a write of the pointer file, which a full
    disk refuses."""
    gone_chat_id = ChatId(f"agent-{uuid4().hex}")
    store = WriteLimitedRecurringChatsStore(recurring_chats=_store_pointing_at(gone_chat_id).read(), writes_left=0)
    entry_before = store.read().chats[RecurringChatKey(_RECURRING_KEY)]
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, mngr_binary, store=store, agent_lister=list)
    try:
        response = client.open(path, method=method, json=_recurrence_body() if method == "POST" else None)
    finally:
        manager.stop()

    assert response.status_code == 409, response.get_data(as_text=True)
    answer = response.get_json()
    assert (answer["outcome"], answer["reason"]) == ("refused", "unavailable")
    assert store.read().chats == {RecurringChatKey(_RECURRING_KEY): entry_before} and not argv_log.exists()


def test_make_main_chat_on_a_recurring_chat_is_answered_409_with_the_sentence_any_refused_chat_gets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page shows the route's detail, which a routine's or the update's chat, which the user did not start,
    fits."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    client, manager, _store = _recurrence_client(tmp_path, monkeypatch, store=_store_pointing_at(chat_id))
    seed_agent_state(manager, chat_id, name="Morning-digest", labels={"display_name": "Morning digest"})
    try:
        response = client.post(f"/api/chats/{chat_id}/make-main")
    finally:
        manager.stop()

    assert response.status_code == 409
    assert response.get_json() == {"detail": "Only a chat you started can be the main chat"}


_ABANDONED_KEY: Final[RecurringChatKey] = RecurringChatKey("routine:inbox-sweep")


class _ChatWithAbandonedRequests(FrozenModel):
    """A recurring chat on its second recurrence, whose first left requests pending, and the app around it."""

    model_config = {"arbitrary_types_allowed": True}

    client: Any
    manager: AgentManager
    messenger: RecordingMngrMessenger
    message_stamps: MessageStampStore
    pointer_store: InMemoryRecurringChatsStore
    chat_id: ChatId
    permission_request_id: str
    secret_request_id: str


def _chat_with_abandoned_requests() -> _ChatWithAbandonedRequests:
    chat_id = ChatId(f"agent-{uuid4().hex}")
    permission_request_id, secret_request_id = f"perm-{uuid4().hex}", f"secret-{uuid4().hex}"
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(
            chats={
                _ABANDONED_KEY: RecurringChatEntry(
                    chat_id=chat_id,
                    recurrence=2,
                    started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                    last_request=None,
                    in_flight=None,
                    abandoned_requests=(permission_request_id, secret_request_id),
                )
            }
        )
    )
    messenger = RecordingMngrMessenger()
    message_stamps = MessageStampStore(path=None)
    manager = AgentManager.build(
        WebSocketBroadcaster(),
        messenger=messenger,
        message_stamps=message_stamps,
        recurring_chats_store=pointer_store,
    )
    seed_agent_state(manager, chat_id, name="Inbox-sweep")
    manager.note_agent_list_known()
    return _ChatWithAbandonedRequests(
        client=create_application(build_test_state(agent_manager=manager)).test_client(),
        manager=manager,
        messenger=messenger,
        message_stamps=message_stamps,
        pointer_store=pointer_store,
        chat_id=chat_id,
        permission_request_id=permission_request_id,
        secret_request_id=secret_request_id,
    )


def _permission_answer(request_id: str) -> str:
    return f"Your permission request for GitHub was granted. (resolution: granted, request_id: {request_id})"


def _secret_answer(request_id: str) -> str:
    return format_secret_resolution_notice(
        SecretResolutionVerdict.STORED, request_id, "data/.secrets/svc.env", ("SVC_TOKEN",), None
    )


@pytest.mark.parametrize("kind", ["permission", "secret"])
def test_a_late_answer_to_a_request_a_previous_recurrence_left_pending_reaches_no_agent_and_is_answered_delivered(
    kind: str,
) -> None:
    """The message is dropped where it arrives, the sender is told it was delivered, so it stops repeating it, and the
    chat is not stamped as messaged; the request leaves the key's list."""
    chat = _chat_with_abandoned_requests()
    answered, still_listed = (
        (chat.permission_request_id, chat.secret_request_id)
        if kind == "permission"
        else (chat.secret_request_id, chat.permission_request_id)
    )
    text = _permission_answer(answered) if kind == "permission" else _secret_answer(answered)

    response = chat.client.post(f"/api/chats/{chat.chat_id}/message", json={"message": text, "message_id": "m-1"})

    assert (response.status_code, response.get_json()) == (200, {"status": "ok"})
    assert chat.messenger.sent == []
    assert chat.message_stamps.read() == {}
    assert chat.pointer_store.read().chats[_ABANDONED_KEY].abandoned_requests == (still_listed,)


@pytest.mark.parametrize("case", ["request-not-listed", "participants-notice", "owners-words"])
def test_a_message_that_is_not_the_late_answer_to_an_abandoned_request_is_delivered_as_today(case: str) -> None:
    """Only the desktop app's or the chat app's own notice for a request on the key's list is dropped. A notice for
    another request, one a participant typed, which the send route prefixes, and the owner's own words naming a listed
    request all reach the agent, and the list is unchanged."""
    chat = _chat_with_abandoned_requests()
    listed = (chat.permission_request_id, chat.secret_request_id)
    match case:
        case "request-not-listed":
            text, headers, delivered = _permission_answer(f"perm-{uuid4().hex}"), {}, None
        case "participants-notice":
            text = _permission_answer(chat.permission_request_id)
            headers, delivered = _identity_header(_VISITOR), f"[from: bob] {text}"
        case _:
            assert case == "owners-words"
            text = f"Did the GitHub request (request_id: {chat.permission_request_id}) ever get an answer?"
            headers, delivered = _identity_header(_OWNER_ACCOUNT), None

    response = chat.client.post(
        f"/api/chats/{chat.chat_id}/message", json={"message": text, "message_id": "m-1"}, headers=headers
    )

    assert (response.status_code, response.get_json()) == (200, {"status": "ok"})
    assert chat.messenger.sent == [(chat.chat_id, delivered if delivered is not None else text)]
    assert chat.pointer_store.read().chats[_ABANDONED_KEY].abandoned_requests == listed


def test_a_late_answer_dropped_at_the_message_route_names_no_chat_and_records_no_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dropped late answer reaches no chat, so it has no effect on one: a chat still called "Chat N" is not named
    from it, and no author annotation is kept for a message no agent was handed."""
    agent_id = f"agent-{uuid4().hex}"
    request_id = f"perm-{uuid4().hex}"
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(
            chats={
                _ABANDONED_KEY: RecurringChatEntry(
                    chat_id=ChatId(agent_id),
                    recurrence=2,
                    started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                    last_request=None,
                    in_flight=None,
                    abandoned_requests=(request_id,),
                )
            }
        )
    )
    authors = AuthorStore(root=tmp_path / "authors")
    completion = ScriptedOneShotCompletion(["GitHub access granted"])
    client, messenger, renames = _client_with_chat_still_called_chat_n(
        tmp_path, monkeypatch, agent_id, completion, recurring_chats_store=pointer_store, authors=authors
    )

    response = client.post(
        f"/api/chats/{agent_id}/message",
        json={"message": _permission_answer(request_id), "message_id": "m-1"},
        headers=_identity_header(_OWNER_ACCOUNT),
    )

    assert (response.status_code, response.get_json()) == (200, {"status": "ok"})
    assert messenger.sent == []
    assert (completion.prompts, renames) == ([], [])
    assert authors.annotations(ChatId(agent_id)) == ()


def test_a_secret_request_a_previous_recurrence_left_pending_is_answered_on_its_card_and_reaches_no_agent() -> None:
    """The chat app's own notice for the answer, sent from the card's route and not through the message route, is
    dropped for a request on the key's list, and delivered for one that is not."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    secret_requests = build_temporary_secret_request_store()
    abandoned = secret_requests.file_request(chat_id, "svc", ("SVC_TOKEN",), "to call the widget API").request
    current = secret_requests.file_request(chat_id, "other", ("OTHER_TOKEN",), "to call the other API").request
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(
            chats={
                _ABANDONED_KEY: RecurringChatEntry(
                    chat_id=chat_id,
                    recurrence=2,
                    started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                    last_request=None,
                    in_flight=None,
                    abandoned_requests=(abandoned.request_id,),
                )
            }
        )
    )
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger, recurring_chats_store=pointer_store)
    seed_agent_state(manager, chat_id, name="Inbox-sweep")
    manager.note_agent_list_known()
    client = create_application(build_test_state(agent_manager=manager, secret_requests=secret_requests)).test_client()

    late = client.post(f"/api/secret-requests/{abandoned.request_id}/submit", json={"values": {"SVC_TOKEN": "v"}})

    assert (late.status_code, late.get_json()["is_notice_delivered"]) == (200, True)
    assert messenger.sent == []
    assert pointer_store.read().chats[_ABANDONED_KEY].abandoned_requests == ()

    answered = client.post(f"/api/secret-requests/{current.request_id}/submit", json={"values": {"OTHER_TOKEN": "w"}})

    assert answered.status_code == 200
    [(sent_to, notice)] = messenger.sent
    assert sent_to == chat_id
    assert notice.startswith("Secret stored: ") and f"request_id: {current.request_id}" in notice
