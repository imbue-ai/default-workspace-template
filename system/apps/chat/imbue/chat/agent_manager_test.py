"""Tests for the AgentManager."""

import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Callable
from collections.abc import Sequence
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from types import FrameType
from typing import Any
from typing import Final
from uuid import uuid4

import pytest
from chat_background_tasks.markers import TaskSource
from latchkey_access.gateway import GatewayAccess
from mngr_cli_contract.contract import assert_mngr_argv_valid
from onboarding_activity.markers import MARKER_DIR_ENV
from onboarding_activity.markers import Marker
from onboarding_activity.markers import is_marked
from oom_priority import bands
from pydantic import Field
from pydantic import SecretStr
from workspace_layout.primitives import ParticipantKey
from workspace_layout.testing import FakeShell
from workspace_layout.testing import connected_client

from imbue.chat.account_labels import account_id_of
from imbue.chat.accounts import Account
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import delete_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.accounts import read_index
from imbue.chat.accounts import resolve_account
from imbue.chat.accounts import set_mru
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import CompactionCause
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.agent_discovery import agent_state_dir
from imbue.chat.agent_manager import AWAITING_CHAT_TIMEOUT_SECONDS
from imbue.chat.agent_manager import AgentManager
from imbue.chat.agent_manager import FAST_ROLE_TEMPLATE
from imbue.chat.agent_manager import FULL_SNAPSHOTS_BEFORE_A_CREATED_AGENT_IS_LET_GO
from imbue.chat.agent_manager import FirstMessage
from imbue.chat.agent_manager import HandoffCapabilities
from imbue.chat.agent_manager import PENDING_COMPACTION_TIMEOUT_SECONDS
from imbue.chat.agent_manager import ROOM_CREATE_SETTINGS
from imbue.chat.agent_manager import UNREADABLE_CHAT_BUSY_REASON
from imbue.chat.agent_manager import UNSEEN_AGENT_DEAD_READING_HOLD
from imbue.chat.agent_manager import UNWATCHED_PENDING_COMPACTION_TIMEOUT_SECONDS
from imbue.chat.agent_manager import _AwaitedChat
from imbue.chat.agent_manager import _FINISHED_TASK_TURN_GRACE_PASSES
from imbue.chat.agent_manager import _SwitchTarget
from imbue.chat.agent_manager import _UNRECORDED_SEND_KEPT_SECONDS
from imbue.chat.agent_manager import _UnrecordedSend
from imbue.chat.agent_manager import _account_binding_args
from imbue.chat.agent_manager import _build_chat_create_command
from imbue.chat.agent_manager import _build_chat_display_label_command
from imbue.chat.agent_manager import _build_chat_rename_command
from imbue.chat.agent_manager import _chat_project_label
from imbue.chat.agent_manager import _ended_agents_left_unarchived
from imbue.chat.agent_manager import _has_new_user_turn_saying
from imbue.chat.agent_manager import _ids_of_user_turns_saying
from imbue.chat.agent_manager import _rename_failure_detail
from imbue.chat.agent_manager import _sends_the_transcript_does_not_hold
from imbue.chat.agent_manager import chat_status_for_agent
from imbue.chat.agent_manager import is_first_message_after_create
from imbue.chat.agent_manager import is_rebind_target
from imbue.chat.agent_manager import launch_fast_identity
from imbue.chat.agent_manager import launch_role_templates
from imbue.chat.agent_manager import resolve_is_busy
from imbue.chat.agent_manager import restart_busy_reason
from imbue.chat.agent_manager import user_turns_refused_for_sign_in
from imbue.chat.authors import author_prefix
from imbue.chat.authors import new_author_annotation
from imbue.chat.auto_open import AutoOpenLedger
from imbue.chat.auto_open import AutoOpenReactor
from imbue.chat.auto_open import chat_root_path
from imbue.chat.autocompact import ChatAutoCompactor
from imbue.chat.background_tasks import BackgroundTask
from imbue.chat.background_tasks import BackgroundTaskReader
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_autocompact import read_autocompact_state
from imbue.chat.chat_autocompact import write_autocompact_state
from imbue.chat.chat_fast_mode import ChatFastModeState
from imbue.chat.chat_fast_mode import read_fast_mode_state
from imbue.chat.chat_handoffs import ALLOW_SETTINGS_NARROWING_ENV
from imbue.chat.chat_handoffs import CREATE_WITHOUT_ACCOUNT_ENV
from imbue.chat.chat_handoffs import SuccessorCreateSpec
from imbue.chat.chat_handoffs import UNDELIVERED_HELD_SEND_DETAIL
from imbue.chat.chat_handoffs import create_command_env
from imbue.chat.chat_rebinds import RebindCancelledError
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatHandoffRecord
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import ChatRecordError
from imbue.chat.chat_records import ChatRecordStore
from imbue.chat.chat_records import FileChatRecordStore
from imbue.chat.chat_records import InMemoryChatRecordStore
from imbue.chat.chat_recurrences import InvalidRecurrenceRequestError
from imbue.chat.chat_recurrences import RecurrenceAnswer
from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceFailed
from imbue.chat.chat_recurrences import RecurrenceInterruptedError
from imbue.chat.chat_recurrences import RecurrenceNotReadyError
from imbue.chat.chat_recurrences import RecurrenceRefusalReason
from imbue.chat.chat_recurrences import RecurrenceRefused
from imbue.chat.chat_recurrences import RecurrenceStarted
from imbue.chat.chat_recurrences import RecurrenceUndo
from imbue.chat.chat_recurrences import entry_of_first_call_in_flight
from imbue.chat.chat_recurrences import replacement_handoff_record
from imbue.chat.chat_recurrences import swap_name
from imbue.chat.chat_seed import FIRST_RUN_SKILL_PATH
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.chat_seed import read_seed_events
from imbue.chat.chat_seed import read_seed_first_message
from imbue.chat.chat_seed import seed_event_id
from imbue.chat.chat_settings import ChatSettings
from imbue.chat.chat_settings import ChatSettingsStore
from imbue.chat.chat_settings import FastModeMode
from imbue.chat.chat_transcript import AGENT_SWITCH_EVENT_TYPE
from imbue.chat.chat_transcript import agent_switch_event_id
from imbue.chat.chat_transcript import switch_in_read
from imbue.chat.compaction_status import COMPACTION_REQUEST_FILENAME
from imbue.chat.compaction_status import read_compaction_request
from imbue.chat.compaction_status import write_compaction_request
from imbue.chat.create_defaults import create_defaults_path
from imbue.chat.first_run_tree import FIRST_RUN_TREE_FILENAME
from imbue.chat.first_run_tree import FirstRunTreeStep
from imbue.chat.first_run_tree import START_DESCRIBE_LABEL
from imbue.chat.first_run_tree import START_FEATURES_LABEL
from imbue.chat.first_run_tree import START_IDEAS_LABEL
from imbue.chat.harnesses.antigravity.queue_tracker import OUTBOX_FILENAME
from imbue.chat.harnesses.antigravity.queue_tracker import drop_tracker
from imbue.chat.harnesses.antigravity.queue_tracker import get_tracker
from imbue.chat.harnesses.codex.activity import CodexActivityTracker
from imbue.chat.harnesses.codex.live_user_turns import was_live_user_turn_broadcast
from imbue.chat.harnesses.codex.model import codex_models_to_options
from imbue.chat.harnesses.codex.model import get_codex_model_options_path
from imbue.chat.harnesses.codex.model import write_codex_model_options
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.message_display import BACKGROUND_TASK_REPORT_TAG
from imbue.chat.harnesses.message_display import FIRST_RUN_KICKOFF_TAG
from imbue.chat.harnesses.message_display import SEED_CONTEXT_TAG
from imbue.chat.harnesses.message_display import SecretResolutionVerdict
from imbue.chat.harnesses.message_display import format_secret_resolution_notice
from imbue.chat.harnesses.mock_transcript_reader_test import ListTranscriptReader
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.registry import get_model_state_path
from imbue.chat.harnesses.session import FileHarnessSession
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.main_chat import MAIN_CHAT_FILENAME
from imbue.chat.main_chat import MAIN_CHAT_INTRODUCTION
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.main_chat import MainChatStore
from imbue.chat.message_stamps import MessageStampStore
from imbue.chat.mock_chat_record_store_test import RefusingChatRecordStore
from imbue.chat.mock_recurring_chats_store_test import UnguardedFileRecurringChatsStore
from imbue.chat.mock_recurring_chats_store_test import WriteLimitedRecurringChatsStore
from imbue.chat.models import AgentCreationError
from imbue.chat.models import AgentDestroyError
from imbue.chat.models import AgentNameConflictError
from imbue.chat.models import AgentRenameError
from imbue.chat.models import AgentStateItem
from imbue.chat.models import AgentStopError
from imbue.chat.models import ChatAccountBinding
from imbue.chat.models import ChatConvergingError
from imbue.chat.models import ChatCreationOutcome
from imbue.chat.models import CreatedChat
from imbue.chat.models import HandoffError
from imbue.chat.models import HandoffFailedStep
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HeldSend
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import ModelApplyError
from imbue.chat.models import ModelPick
from imbue.chat.models import ModelPickRejectedError
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatPhase
from imbue.chat.models import QueuedMessageState
from imbue.chat.models import RecurrenceMembership
from imbue.chat.models import SummaryOutcome
from imbue.chat.models import TransitionKind
from imbue.chat.naming import canonical_agent_name
from imbue.chat.oom_prioritizer import ChatOomPrioritizer
from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceState
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatKind
from imbue.chat.primitives import ChatStatus
from imbue.chat.primitives import CreateTemplate
from imbue.chat.primitives import RECURRENCE_ID_ENV_VAR
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.primitives import recurrence_id_of_first_agent
from imbue.chat.recurrence_cleanup import KEPT_RECURRENCES
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import FinishedRecurrenceRequest
from imbue.chat.recurring_chats import InMemoryRecurringChatsStore
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsStore
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.chat.secret_requests import SecretRequestStore
from imbue.chat.server import create_application
from imbue.chat.sign_in_notices import SIGN_IN_NEEDED_MESSAGE
from imbue.chat.state import ChatAppState
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import Suggestion
from imbue.chat.suggestions import SuggestionSource
from imbue.chat.testing import CONTINUE_CHAT_TEMPLATE_PATH
from imbue.chat.testing import EventsReader
from imbue.chat.testing import RecordingGateway
from imbue.chat.testing import RecordingMngrMessenger
from imbue.chat.testing import ScriptedMngr
from imbue.chat.testing import block_onboarding_markers
from imbue.chat.testing import build_temporary_secret_request_store
from imbue.chat.testing import build_test_state
from imbue.chat.testing import drain_connecting_pushes
from imbue.chat.testing import drain_is_connecting_pushes
from imbue.chat.testing import genuine_user_turn
from imbue.chat.testing import is_chat_connecting
from imbue.chat.testing import is_chat_resending_after_sign_in
from imbue.chat.testing import is_chat_waking_up
from imbue.chat.testing import make_agent_fixture
from imbue.chat.testing import make_chat_agent_entry
from imbue.chat.testing import make_chat_handoff_record
from imbue.chat.testing import make_chat_rebind_record
from imbue.chat.testing import make_two_member_chat_record
from imbue.chat.testing import observer_holding_the_lock
from imbue.chat.testing import put_stand_in_cli_on_path
from imbue.chat.testing import read_create_defaults_type
from imbue.chat.testing import remove_background_task_marker
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import seed_failed_chat
from imbue.chat.testing import serve_app
from imbue.chat.testing import turns_of_first_messages
from imbue.chat.testing import utc_iso_seconds_ago
from imbue.chat.testing import wait_until_true
from imbue.chat.testing import write_background_task_marker
from imbue.chat.testing import write_compacting_marker
from imbue.chat.testing import write_gated_mngr_binary
from imbue.chat.testing import write_last_compaction_record
from imbue.chat.testing import write_recording_mngr_binary
from imbue.chat.testing import write_scripted_mngr_binary
from imbue.chat.testing import write_summary_for_request
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.concurrency_group.errors import ConcurrencyGroupError
from imbue.concurrency_group.subprocess_utils import FinishedProcess
from imbue.concurrency_group.subprocess_utils import ProcessSetupError
from imbue.concurrency_group.thread_utils import ObservableThread
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr.api.find import AgentMatch
from imbue.mngr.api.observe import acquire_observe_lock
from imbue.mngr.api.observe import append_observe_event
from imbue.mngr.api.observe import get_observe_events_dir
from imbue.mngr.api.observe import make_agent_removed_event
from imbue.mngr.api.observe import make_agent_state_event
from imbue.mngr.api.observe import make_full_agent_state_event
from imbue.mngr.api.observe import release_observe_lock
from imbue.mngr.interfaces.data_types import AgentDetails
from imbue.mngr.interfaces.data_types import HostDetails
from imbue.mngr.primitives import AgentId as MngrAgentId
from imbue.mngr.primitives import AgentLifecycleState
from imbue.mngr.primitives import AgentName as MngrAgentName
from imbue.mngr.primitives import CommandString
from imbue.mngr.primitives import HostId
from imbue.mngr.primitives import HostState
from imbue.mngr.primitives import ProviderInstanceName
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_claude.claude_config import COMPACTING_MARKER_FILENAME
from imbue.mngr_codex.app_server_client import CodexModel

# Several tests in this module spin up real watchdog FSEvents observers
# (the activity and model-state watchers). On macOS the FSEvents emitter thread
# occasionally stalls during shutdown, tripping pytest-timeout. Mark the
# whole file as flaky so offload retries it automatically.
pytestmark = pytest.mark.flaky


def _seed_agent(
    manager: AgentManager,
    agent_id: str,
    harness: HarnessType = HarnessType.CLAUDE,
    state: str = "RUNNING",
) -> None:
    """Insert a placeholder ``AgentStateItem`` directly into the tracked map."""
    seed_agent_state(manager, agent_id, name=f"agent-{agent_id}", state=state, harness=harness)


_PROVIDER = ProviderInstanceName("local")


def _agent_details(
    name: str,
    agent_id: MngrAgentId | None = None,
    state: AgentLifecycleState = AgentLifecycleState.RUNNING,
    labels: dict[str, str] | None = None,
    work_dir: str = "/tmp/work",
    host_id: HostId | None = None,
    provider_name: ProviderInstanceName = _PROVIDER,
    create_time: datetime | None = None,
) -> AgentDetails:
    """Build an ``AgentDetails`` with controllable identity, state, and location.

    Mirrors what the observe stream carries: a real lifecycle ``state`` and a
    nested ``HostDetails`` whose id/provider are what ``_build_agent_match`` reads
    to route messages. Fields the manager never inspects are given inert defaults.
    """
    return AgentDetails(
        id=agent_id if agent_id is not None else MngrAgentId(),
        name=MngrAgentName(name),
        type="claude",
        command=CommandString("claude"),
        work_dir=Path(work_dir),
        initial_branch=None,
        create_time=create_time if create_time is not None else datetime.now(timezone.utc),
        start_on_boot=False,
        state=state,
        labels=labels if labels is not None else {},
        host=HostDetails(
            id=host_id if host_id is not None else HostId(),
            name="test-host",
            provider_name=provider_name,
            state=HostState.RUNNING,
        ),
    )


def _visible_report() -> PresenceReport:
    return PresenceReport(
        instance_id="page-1", client_id="client-1", state=PresenceState.VISIBLE, is_focused=False, sequence=1
    )


def _drain(q: queue.Queue[str | None]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while not q.empty():
        raw = q.get_nowait()
        if raw is None:
            break
        out.append(json.loads(raw))
    return out


def _last_chats_updated(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    for message in reversed(messages):
        if message.get("type") == "chats_updated":
            return message
    return None


@pytest.fixture(autouse=True)
def _signed_in_account() -> None:
    """One account, because creating a chat now requires one.

    There is no shared login to fall back to: `resolve_binding` raises rather than returning
    None, so a chat create with no account is refused. Autouse because every create in this
    module wants the ordinary case; the two that care about a SPECIFIC account mint their own
    and pass its id, and this one is simply not chosen.
    """
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")


def test_get_agents_initially_empty(agent_manager: AgentManager) -> None:
    agents = agent_manager.get_agents()
    assert agents == []


def test_get_provisional_chats_initially_empty(agent_manager: AgentManager) -> None:
    protos = agent_manager.get_provisional_chats()
    assert protos == []


def test_the_shown_chat_ids_are_the_listed_chats_then_the_provisional_ones(agent_manager: AgentManager) -> None:
    seed_agent_state(agent_manager, "agent-listed-1", name="Chat-1")
    seed_failed_chat(agent_manager, ChatId("agent-provisional-2"), "Chat-2")

    assert agent_manager.get_shown_chat_ids() == [ChatId("agent-listed-1"), ChatId("agent-provisional-2")]


@pytest.mark.parametrize("chat_ref", ["", "   "])
def test_a_blank_chat_ref_names_no_chat(agent_manager: AgentManager, chat_ref: str) -> None:
    """A route or instance key can hand the manager a blank id; that names nothing rather than
    tripping over the chat id primitive's own validation."""
    seed_agent_state(agent_manager, "agent-1", name="Chat-1")

    assert agent_manager.get_chat_snapshot(chat_ref) is None
    assert agent_manager.get_provisional_chat(chat_ref) is None
    assert agent_manager.discard_provisional_chat(chat_ref) is False


def test_get_chat_snapshots(agent_manager: AgentManager) -> None:
    with agent_manager._lock:
        agent_manager._agents["a1"] = AgentStateItem(
            id="a1",
            name="agent-one",
            state="RUNNING",
            labels={"user_created": "true"},
            work_dir="/tmp/work",
        )

    serialized = [snapshot.model_dump(mode="json") for snapshot in agent_manager.get_chat_snapshots()]
    assert len(serialized) == 1
    assert serialized[0]["chat_id"] == "a1"
    assert serialized[0]["name"] == "agent-one"
    assert serialized[0]["labels"] == {"user_created": "true"}
    assert serialized[0]["agent_ids"] == ["a1"]
    assert serialized[0]["handoff"] is None
    assert serialized[0]["active_agent"]["agent_id"] == "a1"
    assert serialized[0]["active_agent"]["activity_state"] is None


def test_resolve_agent_work_dir_from_own_env(agent_manager: AgentManager) -> None:
    with agent_manager._lock:
        result = agent_manager._resolve_agent_work_dir("test-agent-id")
    assert result == "/tmp/test-work"


def test_resolve_agent_work_dir_from_tracked_agent(agent_manager: AgentManager) -> None:
    with agent_manager._lock:
        agent_manager._agents["other-agent"] = AgentStateItem(
            id="other-agent",
            name="other",
            state="RUNNING",
            labels={},
            work_dir="/tmp/other-work",
        )
        result = agent_manager._resolve_agent_work_dir("other-agent")
    assert result == "/tmp/other-work"


def test_resolve_agent_work_dir_returns_none_for_unknown(agent_manager: AgentManager) -> None:
    with agent_manager._lock:
        result = agent_manager._resolve_agent_work_dir("unknown-id")
    assert result is None


def test_create_chat_broadcasts_provisional_chat_created(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """The provisional_chat_created broadcast fires before the creation thread runs."""
    q = broadcaster.register()

    created = agent_manager.create_chat("test-chat")
    agent_manager.stop()

    assert isinstance(created.chat_id, str)
    assert len(created.chat_id) > 0
    assert created.name == "test-chat"
    assert created.display_name == "test-chat"

    raw = q.get_nowait()
    assert raw is not None
    proto_msg = json.loads(raw)
    assert proto_msg["type"] == "provisional_chat_created"
    assert proto_msg["chat_id"] == created.chat_id
    assert proto_msg["name"] == "test-chat"
    assert proto_msg["phase"] == "creating"


def test_a_change_to_the_account_index_tells_every_page_to_read_the_account_list_again(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """Removing an account (from any page or process) is pushed at once, so a chat on it shows it before its next send."""
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    agent_manager._accounts_index_poller.poll_once()
    q = broadcaster.register()

    agent_manager._accounts_index_poller.poll_once()
    assert q.empty()

    delete_account(account_id)
    agent_manager._accounts_index_poller.poll_once()

    raw = q.get_nowait()
    assert raw is not None
    assert json.loads(raw) == {"type": "accounts_updated"}
    assert q.empty()


def test_create_codex_chat_broadcasts_provisional_chat_created_with_its_account(
    agent_manager: AgentManager,
    broadcaster: WebSocketBroadcaster,
    git_work_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The proto message names the account the chat launches on, so a retry can reuse it."""
    q = broadcaster.register()

    with agent_manager._lock:
        agent_manager._agents[agent_manager._own_agent_id] = AgentStateItem(
            id=agent_manager._own_agent_id,
            name="primary",
            state="RUNNING",
            labels={},
            work_dir=str(git_work_dir),
        )

    codex_account_id, _ = mint_account_dir()
    commit_account(codex_account_id, "openai", "OpenAI")
    created = agent_manager.create_chat("test-codex", account_id=codex_account_id)
    agent_manager.stop()

    assert isinstance(created.chat_id, str)

    raw = q.get_nowait()
    assert raw is not None
    proto_msg = json.loads(raw)
    assert proto_msg["type"] == "provisional_chat_created"
    assert proto_msg["phase"] == "creating"
    assert proto_msg["account_id"] == codex_account_id


def test_create_chat_launches_a_failed_chat_under_its_id_and_name(agent_manager: AgentManager) -> None:
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1")
    _tracked_chat(agent_manager, "agent-2", "Chat-2", display_name="Chat 2")

    created = agent_manager.create_chat("", chat_id=failed.chat_id)
    agent_manager.stop()

    assert created.chat_id == failed.chat_id
    assert created.display_name == failed.name


def test_create_chat_refuses_launching_an_id_it_did_not_mint(agent_manager: AgentManager) -> None:
    with agent_manager._lock:
        agent_manager._provisional_chats[ChatId("proto-1")] = ProvisionalChat(
            chat_id=ChatId("proto-1"), name="Chat 1", phase=ProvisionalChatPhase.CREATING
        )
    with pytest.raises(AgentCreationError):
        agent_manager.create_chat("", chat_id="never-minted")
    with pytest.raises(AgentCreationError):
        agent_manager.create_chat("", chat_id="proto-1")
    agent_manager.stop()


def test_create_chat_refuses_a_name_or_project_beside_a_minted_id(agent_manager: AgentManager) -> None:
    """A chat minted earlier keeps the name and project it was minted with: a launch that names either
    is refused rather than answered with a different name than it asked for."""
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1")
    with pytest.raises(AgentCreationError, match="keeps the name and project"):
        agent_manager.create_chat("Renamed", chat_id=failed.chat_id)
    with pytest.raises(AgentCreationError, match="keeps the name and project"):
        agent_manager.create_chat("", project_id="project-1", chat_id=failed.chat_id)
    failed_proto = agent_manager.get_provisional_chat(failed.chat_id)
    assert failed_proto is not None
    assert failed_proto.phase is ProvisionalChatPhase.FAILED
    agent_manager.stop()


def test_create_chat_refuses_a_message_beside_a_minted_id(agent_manager: AgentManager) -> None:
    """A chat minted earlier keeps the first message it was minted with; a launch cannot reseed it."""
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1", message="/welcome-tour")
    with pytest.raises(AgentCreationError, match="first message"):
        agent_manager.create_chat("", chat_id=failed.chat_id, message="something else")
    failed_proto = agent_manager.get_provisional_chat(failed.chat_id)
    assert failed_proto is not None
    assert failed_proto.message == "/welcome-tour"
    assert failed_proto.phase is ProvisionalChatPhase.FAILED
    agent_manager.stop()


def test_a_chat_created_with_a_message_starts_on_it(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """A chat created with its own first message carries it on its provisional record."""
    q = broadcaster.register()

    seeded = agent_manager.create_chat("seeded-chat", message="Teach me about Imbue Studio")
    agent_manager.stop()

    raw = q.get_nowait()
    assert raw is not None
    proto_msg = json.loads(raw)
    assert proto_msg["chat_id"] == seeded.chat_id
    assert proto_msg["message"] == "Teach me about Imbue Studio"


@pytest.mark.parametrize(("is_fast", "expected"), [(True, ("fast",)), (False, ())])
def test_launch_role_templates_follow_the_chats_fast_mode(is_fast: bool, expected: tuple[str, ...]) -> None:
    """A chat starts fast when its fast mode calls for it; nothing else rides the templates."""
    assert launch_role_templates(is_fast) == expected


def test_a_chat_created_with_nothing_to_say_is_created_without_a_first_message(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No greeting rides a silent create: the chat waits for the user's first message."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    try:
        created = manager.create_chat("")
        wait_until_true(
            lambda: manager.get_provisional_chat(created.chat_id) is None, 10, "the provisional chat's completion"
        )
    finally:
        manager.stop()

    (argv_line,) = argv_log.read_text().splitlines()
    assert "--message" not in argv_line
    assert "--template welcome" not in argv_line


def test_a_new_chat_takes_the_workspaces_default_fast_mode_and_keeps_it_in_its_folder(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default decides the launch and is written as the chat's own mode, so a later change to
    the default leaves this chat where it was."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(fast_mode_default=FastModeMode.OFF))
    manager = AgentManager.build(
        broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats", chat_settings=settings
    )
    try:
        created = manager.create_chat("", message="hello")
        wait_until_true(
            lambda: manager.get_provisional_chat(created.chat_id) is None, 10, "the provisional chat's completion"
        )
    finally:
        manager.stop()

    (argv_line,) = argv_log.read_text().splitlines()
    assert "--template fast" not in argv_line
    assert read_fast_mode_state(tmp_path / "chats" / created.chat_id) == ChatFastModeState(mode=FastModeMode.OFF)
    assert manager.get_fast_mode_state(ChatId(created.chat_id)).mode is FastModeMode.OFF


@pytest.mark.parametrize(("is_default_on", "expected_label"), [(True, "autocompact=on"), (False, "autocompact=off")])
def test_a_new_chat_is_labeled_with_the_workspaces_default_idle_compaction_and_keeps_it_in_its_folder(
    is_default_on: bool,
    expected_label: str,
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(autocompact_default=is_default_on))
    manager = AgentManager.build(
        broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats", chat_settings=settings
    )
    try:
        created = manager.create_chat("", message="hello")
        wait_until_true(
            lambda: manager.get_provisional_chat(created.chat_id) is None, 10, "the provisional chat's completion"
        )
        # A later change of the default leaves this chat where it was.
        settings.write(ChatSettings(autocompact_default=not is_default_on))
        state = manager.get_autocompact_state(ChatId(created.chat_id))
        agent = manager.get_agent_by_id(created.chat_id)
    finally:
        manager.stop()

    (argv_line,) = argv_log.read_text().splitlines()
    assert f"--label {expected_label}" in argv_line
    assert state == ChatAutocompactState(is_enabled=is_default_on)
    assert agent is not None and f"autocompact={agent.labels['autocompact']}" == expected_label


def _created_chat_argv(broadcaster: WebSocketBroadcaster, mngr_dir: Path, **create_arguments: Any) -> list[str]:
    """The ``mngr create`` one ``create_chat("Morning digest", message="hello", ...)`` runs, its minted id written
    as ``<chat-id>`` so two creates compare token for token."""
    mngr_dir.mkdir()
    mngr_binary, argv_log = write_recording_mngr_binary(mngr_dir)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=mngr_dir / "chats")
    try:
        created = manager.create_chat("Morning digest", message="hello", **create_arguments)
        wait_until_true(
            lambda: manager.get_provisional_chat(created.chat_id) is None, 10, "the provisional chat's completion"
        )
    finally:
        manager.stop()
    (argv_line,) = argv_log.read_text().splitlines()
    return argv_line.replace(created.chat_id, "<chat-id>").split()


def test_a_chat_is_created_from_the_create_template_its_caller_names_and_from_chat_otherwise(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    automation = _created_chat_argv(broadcaster, tmp_path / "automation", create_template=CreateTemplate.AUTOMATION)
    plain = _created_chat_argv(broadcaster, tmp_path / "plain")

    assert [plain[i + 1] for i, tok in enumerate(plain) if tok == "--template"] == ["chat"]
    assert [automation[i + 1] for i, tok in enumerate(automation) if tok == "--template"] == ["automation"]
    assert [CreateTemplate.CHAT if tok == CreateTemplate.AUTOMATION else tok for tok in automation] == plain


def test_a_handoffs_successor_starts_fast_only_when_the_chats_mode_calls_for_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    try:
        chat_id = ChatId("agent-fastchat")
        spec = SuccessorCreateSpec(
            name="Chat 1",
            chat_id=chat_id,
            agent_id="agent-next",
            harness=HarnessType.CLAUDE,
            project_id="",
            account_id="acct-1",
            extra_labels=(),
        )
        # No mode of its own: the workspace default (off) launches at standard speed.
        assert "fast" not in manager._build_successor_create_command(spec)
        manager.set_fast_mode_state(chat_id, ChatFastModeState(mode=FastModeMode.AUTO))
        assert "fast" in manager._build_successor_create_command(spec)
        manager.set_fast_mode_state(chat_id, ChatFastModeState(mode=FastModeMode.AUTO, is_switched=True))
        assert "fast" not in manager._build_successor_create_command(spec)
        manager.set_fast_mode_state(chat_id, ChatFastModeState(mode=FastModeMode.ON))
        assert "fast" in manager._build_successor_create_command(spec)
    finally:
        manager.stop()


def test_a_successor_is_created_from_the_create_template_its_spec_names_and_a_handoffs_from_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A recurrence creates its next agent through the successor's create, from its recipe's template; a handoff's
    spec names none, and its create is the one every chat's is."""
    arguments: dict[str, Any] = {
        "name": "Morning digest",
        "chat_id": ChatId("agent-digest"),
        "agent_id": "agent-next",
        "harness": HarnessType.CLAUDE,
        "project_id": "",
        "account_id": "acct-1",
        "extra_labels": ("chat_id=agent-digest", "chat_seq=2"),
    }
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    try:
        handoff = manager._build_successor_create_command(SuccessorCreateSpec(**arguments))
        recurrence = manager._build_successor_create_command(
            SuccessorCreateSpec(**arguments, create_template=CreateTemplate.AUTOMATION)
        )
    finally:
        manager.stop()

    assert [handoff[i + 1] for i, tok in enumerate(handoff) if tok == "--template"] == ["chat"]
    assert [recurrence[i + 1] for i, tok in enumerate(recurrence) if tok == "--template"] == ["automation"]
    assert [CreateTemplate.CHAT if tok == CreateTemplate.AUTOMATION else tok for tok in recurrence] == handoff
    assert_mngr_argv_valid(recurrence)


def test_a_chat_that_launches_fast_switches_only_the_fast_axis_on() -> None:
    """A codex agent's launch speed is set by a switch once it is up: fast on, its own model and effort kept."""
    live = ModelIdentity(model_id="gpt-6.1-sol", effort="medium", fast=False)

    assert launch_fast_identity(ChatFastModeState(mode=FastModeMode.ON), live) == ModelIdentity(
        model_id="gpt-6.1-sol", effort="medium", fast=True
    )
    assert launch_fast_identity(ChatFastModeState(mode=FastModeMode.AUTO), live) == ModelIdentity(
        model_id="gpt-6.1-sol", effort="medium", fast=True
    )
    # Before the agent has recorded a selection, the fast axis alone is still enough to switch.
    assert launch_fast_identity(ChatFastModeState(mode=FastModeMode.ON), None) == ModelIdentity(
        model_id="", effort=None, fast=True
    )


@pytest.mark.parametrize(
    ("harness", "is_picked", "launches_fast", "expected"),
    [
        (HarnessType.CLAUDE, False, False, False),
        # claude launches fast through the template, so its message can still ride the create.
        (HarnessType.CLAUDE, False, True, False),
        (HarnessType.CLAUDE, True, False, True),
        (HarnessType.CODEX, False, False, False),
        # codex is switched fast once it is up, which has to land before its first turn.
        (HarnessType.CODEX, False, True, True),
        (HarnessType.ROOM, False, False, True),
    ],
)
def test_a_new_chats_first_message_follows_the_create_when_something_must_be_set_before_its_first_turn(
    harness: HarnessType, is_picked: bool, launches_fast: bool, expected: bool
) -> None:
    assert is_first_message_after_create(harness, is_picked, launches_fast) is expected


def test_a_chat_that_does_not_launch_fast_is_not_switched() -> None:
    live = ModelIdentity(model_id="gpt-6.1-sol", effort="medium", fast=False)

    assert launch_fast_identity(ChatFastModeState(mode=FastModeMode.OFF), live) is None
    assert launch_fast_identity(ChatFastModeState(mode=FastModeMode.AUTO, is_switched=True), live) is None


def test_a_handoffs_successor_is_created_and_tracked_with_the_chats_idle_compaction_setting(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    account = _openai_account()
    try:
        manager.set_autocompact_state(ChatId(first), ChatAutocompactState(is_enabled=False))
        manager.begin_handoff(ChatId(first), account, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)

        record = _wait_until_settled(store, ChatId(first))
        successor = manager.get_agent_by_id(record.agents[1].agent_id)
    finally:
        manager.stop()

    (create_line,) = [line for line in argv_log.read_text().splitlines() if line.startswith("create ")]
    assert "--label autocompact=off" in create_line
    assert successor is not None and successor.labels["autocompact"] == "off"


def _seed_turns() -> tuple[SeedTurn, ...]:
    return (
        SeedTurn(role=SeedRole.USER, text="Wait.. what is honest software?"),
        SeedTurn(role=SeedRole.ASSISTANT, text="Software that works for you."),
        SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready! How would you like to start?"),
    )


def _seed_files_root(tmp_path: Path) -> Path:
    """Where a seeded test's manager keeps its chats' seed files."""
    return tmp_path / "chats"


def _seed_manager(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    store: InMemoryChatRecordStore | None = None,
    mngr_binary: str | None = None,
    auto_open: AutoOpenReactor | None = None,
) -> tuple[AgentManager, InMemoryChatRecordStore]:
    """A manager for the seeded-chat tests: over ``store`` (a fresh one when None), its seed files
    under ``tmp_path``, its agent list read, and the manager's own ``mngr`` unless a recording one is given."""
    store = store if store is not None else InMemoryChatRecordStore()
    manager = AgentManager.build(
        broadcaster,
        mngr_binary=mngr_binary if mngr_binary is not None else "mngr",
        auto_open=auto_open,
        chat_record_store=store,
        chat_files_root=_seed_files_root(tmp_path),
    )
    manager.note_agent_list_known()
    return manager, store


def test_seed_chat_opens_a_provisional_chat_awaiting_its_first_send_on_the_seeded_turns(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The Imbue Studio app's conversation becomes the chat's first segment: the record names the seed
    as its only member, the seed file holds the turns, and the chat is listed awaiting the user."""
    manager, store = _seed_manager(broadcaster, tmp_path)
    q = broadcaster.register()
    try:
        created = manager.seed_chat("Getting started", _seed_turns())

        chat_id = ChatId(created.chat_id)
        assert created.display_name == "Getting started"
        provisional = manager.get_provisional_chat(created.chat_id)
        assert provisional is not None
        assert provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert provisional.is_seeded is True
        record = store.read(chat_id)
        assert record is not None
        assert record.is_seed_only and record.seed_title == "Getting started"
        assert record.agents[0].final_event_count == 3
        events = read_seed_events(_seed_files_root(tmp_path) / chat_id)
        assert [event["type"] for event in events] == ["user_message", "assistant_message", "assistant_message"]
        assert events[0]["event_id"] == seed_event_id(chat_id, 0)
        # The seed reads back as the chat's one (ended) segment.
        segments = manager.get_chat_segments(chat_id)
        assert segments is not None
        (segment,) = segments
        assert segment.agent.harness is HarnessType.SEED and segment.is_active is False
        raw = q.get_nowait()
        assert raw is not None
        broadcast = json.loads(raw)
        assert broadcast["type"] == "provisional_chat_created"
        assert broadcast["chat_id"] == created.chat_id
        # The welcome chat is the workspace's main chat before its first send, and the list says so.
        assert _next_chat_listing(q)["main_chat_id"] == created.chat_id
    finally:
        manager.stop()


def test_a_seeded_chat_is_launched_by_its_first_send_as_the_seeds_successor(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user's first message launches the chat's first real agent: a fresh id under the
    chat's, joining the record as its second member, with the membership labels a handoff's
    successor carries, and the message it was sent."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        launched = manager.create_chat("", chat_id=seeded.chat_id, message="Let's build something")
        # The create runs on a thread; stopping the manager before it lands would kill the fake mngr.
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )
    finally:
        manager.stop()

    assert launched.chat_id == seeded.chat_id
    assert launched.display_name == "Getting started"
    assert manager.get_provisional_chat(seeded.chat_id) is None
    assert manager.get_main_chat_id() == ChatId(seeded.chat_id)
    record = store.read(ChatId(seeded.chat_id))
    assert record is not None
    seed, agent = record.agents
    assert agent.seq == 2 and agent.agent_id != seeded.chat_id
    assert agent.harness is HarnessType.CLAUDE and agent.ended_at is None
    assert manager.get_agent_by_id(agent.agent_id) is not None
    (argv_line,) = argv_log.read_text().splitlines()
    argv = argv_line.split()
    templates = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"]
    # A new chat starts at standard speed (the workspace's default fast mode is off), so no fast template.
    assert templates == ["chat"]
    assert f"chat_id={seeded.chat_id}" in argv and "chat_seq=2" in argv
    assert "Let's" in argv_line


def test_a_seeded_chats_launch_carries_the_conversation_the_chat_opened_on(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first agent joins a conversation it cannot see: the seed is a segment this app renders
    from a file, not a transcript any harness could read. So the launch hands it that conversation
    ahead of the user's own words -- which is the whole of what a reply like "1" means."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    turns = (
        SeedTurn(role=SeedRole.USER, text="Wait.. what is honest software?"),
        SeedTurn(role=SeedRole.ASSISTANT, text="Software that works for you."),
        SeedTurn(
            role=SeedRole.ASSISTANT,
            text="## Your workspace is ready\n\n### 1. Take a tour\n\n### 2. Bring a repository over",
        ),
    )
    try:
        seeded = manager.seed_chat("Getting started", turns)
        manager.create_chat("", chat_id=seeded.chat_id, message="1")
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )
    finally:
        manager.stop()

    # The recorded argv flattens the message's newlines, so the seeded turns are matched by the
    # lines that carry their sense: the options a reply of "1" can only mean one of.
    (recorded,) = argv_log.read_text().splitlines()
    assert "Wait.. what is honest software?" in recorded
    assert "### 1. Take a tour" in recorded and "### 2. Bring a repository over" in recorded
    # The user's own words close the message, so the agent answers them and not the context.
    assert recorded.endswith(f"</{SEED_CONTEXT_TAG}> 1")


def test_a_seeded_chat_launched_as_the_user_signs_in_starts_silent_and_its_first_send_carries_the_conversation(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sign-in that makes the workspace's first account launches the welcome chat's agent before the user has
    typed: the create carries no message, the record marks the seed as pending, and the first send since carries
    the conversation ahead of the user's words, once it has gone through; a slash command goes as typed and leaves
    the seed pending, and so do a send to a room and one the harness could not take yet."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        launched = manager.create_chat("", chat_id=seeded.chat_id)
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )

        assert launched.chat_id == seeded.chat_id
        record = store.read(chat_id)
        assert record is not None
        assert len(record.agents) == 2 and record.is_seed_pending is True
        (argv_line,) = argv_log.read_text().splitlines()
        assert "--message" not in argv_line.split()

        delivered: list[str] = []
        assert (
            manager.carry_pending_seed(
                chat_id, HarnessType.CLAUDE, "/model opus", _delivering(delivered, SendOutcome.OK)
            )
            is SendOutcome.OK
        )
        assert delivered == ["/model opus"]
        assert _is_seed_pending(store, chat_id) is True
        assert (
            manager.carry_pending_seed(
                chat_id, HarnessType.ROOM, "just say hi", _delivering(delivered, SendOutcome.OK)
            )
            is SendOutcome.OK
        )
        assert delivered[-1] == "just say hi"
        assert _is_seed_pending(store, chat_id) is True
        assert (
            manager.carry_pending_seed(chat_id, HarnessType.CLAUDE, "1", _delivering(delivered, SendOutcome.NOT_READY))
            is SendOutcome.NOT_READY
        )
        assert delivered[-1].startswith(f"<{SEED_CONTEXT_TAG}>")
        assert _is_seed_pending(store, chat_id) is True
        assert (
            manager.carry_pending_seed(chat_id, HarnessType.CLAUDE, "1", _delivering(delivered, SendOutcome.OK))
            is SendOutcome.OK
        )
        carried = delivered[-1]
        assert carried.startswith(f"<{SEED_CONTEXT_TAG}>") and carried.endswith(f"</{SEED_CONTEXT_TAG}>\n1")
        assert "Wait.. what is honest software?" in carried
        assert _is_seed_pending(store, chat_id) is False
        assert (
            manager.carry_pending_seed(chat_id, HarnessType.CLAUDE, "2", _delivering(delivered, SendOutcome.OK))
            is SendOutcome.OK
        )
        assert delivered[-1] == "2"
    finally:
        manager.stop()


def test_a_send_that_overlaps_the_one_carrying_the_seed_goes_as_typed(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two clients can post to the chat at once and the route serializes nothing: while one send is delivering
    the seeded conversation, another must not carry it again, and the seed is still marked delivered once the
    carrying send has gone through."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id)
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )
        delivered: list[str] = []

        def deliver_while_another_send_arrives(text: str) -> SendOutcome:
            delivered.append(text)
            assert (
                manager.carry_pending_seed(chat_id, HarnessType.CLAUDE, "2", _delivering(delivered, SendOutcome.OK))
                is SendOutcome.OK
            )
            return SendOutcome.OK

        assert (
            manager.carry_pending_seed(chat_id, HarnessType.CLAUDE, "1", deliver_while_another_send_arrives)
            is SendOutcome.OK
        )
        assert delivered[0].startswith(f"<{SEED_CONTEXT_TAG}>") and delivered[0].endswith("\n1")
        assert delivered[1] == "2"
        assert _is_seed_pending(store, chat_id) is False
    finally:
        manager.stop()


def test_a_send_kept_while_a_seeded_chats_silent_launch_ran_carries_the_conversation_as_the_agent_lands(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A send the chat app kept while the silent launch's create ran is the first send since: it carries the
    seeded conversation ahead of the user's words as the agent lands, and the send kept behind it goes as typed."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, _argv_log, gate = write_gated_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    delivered: list[str] = []
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: delivered.append(text) or SendOutcome.OK,
        )
    )
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id)
        assert manager.hold_send_for_chat_being_created(chat_id, "m-1", "1", HeldSendOrigin.CLIENT)
        assert manager.hold_send_for_chat_being_created(chat_id, "m-2", "2", HeldSendOrigin.CLIENT)

        gate.touch()
        wait_until_true(lambda: len(delivered) == 2, 10, "the delivery of the sends kept for the agent")

        carried, plain = delivered
        assert carried.startswith(f"<{SEED_CONTEXT_TAG}>") and carried.endswith(f"</{SEED_CONTEXT_TAG}>\n1")
        assert "Wait.. what is honest software?" in carried
        assert plain == "2"
        assert _is_seed_pending(store, chat_id) is False
    finally:
        manager.stop()


def test_a_send_kept_while_a_seeded_chat_was_made_a_room_is_appended_as_typed(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A room has no agent to need the seeded conversation, and its page shows it as the chat's earlier segment:
    the send kept for it lands as typed and the seed stays pending, as a send to the room does."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, _argv_log, gate = write_gated_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    delivered: list[str] = []
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: delivered.append(text) or SendOutcome.OK,
        )
    )
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id, kind=ChatKind.ROOM)
        assert manager.hold_send_for_chat_being_created(chat_id, "m-1", "just say hi", HeldSendOrigin.CLIENT)

        gate.touch()
        wait_until_true(lambda: len(delivered) == 1, 10, "the delivery of the send kept for the room")

        assert delivered == ["just say hi"]
        assert _is_seed_pending(store, chat_id) is True
    finally:
        manager.stop()


def _is_seed_pending(store: InMemoryChatRecordStore, chat_id: ChatId) -> bool:
    record = store.read(chat_id)
    assert record is not None
    return record.is_seed_pending


def _delivering(delivered_out: list[str], outcome: SendOutcome) -> Callable[[str], SendOutcome]:
    """A delivery that records the text it was given in ``delivered_out`` and answers ``outcome``."""

    def deliver(text: str) -> SendOutcome:
        delivered_out.append(text)
        return outcome

    return deliver


def test_a_send_to_an_unseeded_or_unknown_chat_is_delivered_as_given(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    delivered: list[str] = []
    try:
        assert (
            manager.carry_pending_seed(
                ChatId("agent-nobody"), HarnessType.CLAUDE, "hello", _delivering(delivered, SendOutcome.OK)
            )
            is SendOutcome.OK
        )
        assert delivered == ["hello"]
    finally:
        manager.stop()


def test_a_first_run_chat_started_as_its_owner_leaves_the_provider_page_is_sent_nothing_until_they_pick(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first-run workspace's owner connects a provider and has typed nothing: the agent is started with no
    message, as any seeded chat's is, so it says nothing until the user picks or types. The first send then
    carries the welcome and where the reply to a start suggestion is written."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        chat_id = ChatId(seeded.chat_id)
        manager.finish_first_run_provider_step()
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )

        record = store.read(chat_id)
        assert record is not None
        assert len(record.agents) == 2 and record.is_seed_pending is True
        (create_line,) = [line for line in argv_log.read_text().splitlines() if line.startswith("create ")]
        assert "--message" not in create_line.split()
        assert FIRST_RUN_KICKOFF_TAG not in create_line and FIRST_RUN_WELCOME[0].text not in create_line

        delivered: list[str] = []
        assert (
            manager.carry_pending_seed(
                chat_id, HarnessType.CLAUDE, START_FEATURES_LABEL, _delivering(delivered, SendOutcome.OK)
            )
            is SendOutcome.OK
        )
        (carried,) = delivered
        assert carried.startswith(f"<{SEED_CONTEXT_TAG}>")
        assert carried.endswith(f"</{SEED_CONTEXT_TAG}>\n{START_FEATURES_LABEL}")
        for turn in FIRST_RUN_WELCOME:
            assert turn.text in carried
        assert FIRST_RUN_SKILL_PATH in carried
        assert _is_seed_pending(store, chat_id) is False
    finally:
        manager.stop()


def test_a_first_run_seed_offers_the_start_suggestions_under_the_welcomes_last_turn(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The first-run chat opens with replies to click, stored before any agent exists; a chat seeded on
    another conversation gets none."""
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        first_run = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        ordinary = manager.seed_chat("Getting started", _seed_turns())

        chat_id = ChatId(first_run.chat_id)
        last_event = read_seed_events(_seed_files_root(tmp_path) / chat_id)[-1]
        assert last_event["text"] == "**How do you want to start?**"
        assert manager.get_chat_suggestions(chat_id) == ChatSuggestions(
            after_event_id=last_event["event_id"],
            source=SuggestionSource.FIXED,
            suggestions=(
                Suggestion(suggestion_id="start-describe", label=START_DESCRIBE_LABEL, is_recommended=False),
                Suggestion(suggestion_id="start-ideas", label=START_IDEAS_LABEL, is_recommended=False),
                Suggestion(suggestion_id="start-features", label=START_FEATURES_LABEL, is_recommended=False),
            ),
        )
        assert manager.get_chat_suggestions(ChatId(ordinary.chat_id)) is None
    finally:
        manager.stop()


def test_a_first_run_chats_tree_starts_at_the_welcome_and_moves_with_each_message_its_user_sends(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        chat_id = ChatId(manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True).chat_id)
        steps = [manager.get_first_run_tree_step(chat_id)]

        for message in (START_IDEAS_LABEL, "Sales, Money, ", "Show me some ideas", "More ideas", "Something else"):
            manager.advance_first_run_tree(chat_id, message)
            steps.append(manager.get_first_run_tree_step(chat_id))

        assert steps == [
            FirstRunTreeStep.START,
            FirstRunTreeStep.CATEGORIES,
            FirstRunTreeStep.CONNECTORS,
            FirstRunTreeStep.IDEAS,
            FirstRunTreeStep.IDEAS,
            FirstRunTreeStep.DONE,
        ]
    finally:
        manager.stop()


def test_a_slash_command_leaves_a_first_run_chats_tree_where_it_stands(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A command is a word to the harness, not an answer to the welcome, so the start suggestions still apply."""
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        chat_id = ChatId(manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True).chat_id)

        manager.advance_first_run_tree(chat_id, "/model")

        assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.START
    finally:
        manager.stop()


def test_a_chat_that_is_no_first_run_chat_has_no_tree(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        chat_id = ChatId(manager.seed_chat("Getting started", _seed_turns()).chat_id)

        manager.advance_first_run_tree(chat_id, START_IDEAS_LABEL)

        assert manager.get_first_run_tree_step(chat_id) is None
        assert not (_seed_files_root(tmp_path) / chat_id / FIRST_RUN_TREE_FILENAME).exists()
    finally:
        manager.stop()


def test_a_first_run_chat_seeded_before_the_tree_was_recorded_is_at_the_start_until_its_agent_joins(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workspace updated across the change keeps a first conversation already under way out of the tree."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        chat_id = ChatId(seeded.chat_id)
        (_seed_files_root(tmp_path) / chat_id / FIRST_RUN_TREE_FILENAME).unlink()
        step_before_any_agent = manager.get_first_run_tree_step(chat_id)
        is_pending_before_any_agent = manager.is_first_conversation_pending()

        manager.finish_first_run_provider_step()
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )

        assert step_before_any_agent is FirstRunTreeStep.START
        assert is_pending_before_any_agent is True
        assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.DONE
        assert manager.is_first_conversation_pending() is False
    finally:
        manager.stop()


def _queued_chat_listings(q: queue.Queue[str | None]) -> list[dict[str, Any]]:
    """Every ``chats_updated`` message waiting on ``q``, in order, taking all that is queued off it."""
    listings: list[dict[str, Any]] = []
    while not q.empty():
        raw = q.get_nowait()
        assert raw is not None
        message = json.loads(raw)
        if message["type"] == "chats_updated":
            listings.append(message)
    return listings


def test_no_first_conversation_is_pending_in_a_workspace_with_no_first_run_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    q = broadcaster.register()
    try:
        is_pending_with_no_chat = manager.is_first_conversation_pending()
        manager.seed_chat("Getting started", _seed_turns())

        assert is_pending_with_no_chat is False
        assert manager.is_first_conversation_pending() is False
        assert [listing["is_first_conversation_pending"] for listing in _queued_chat_listings(q)] == [False]
    finally:
        manager.stop()


def test_a_first_conversation_is_pending_until_its_tree_is_done_and_the_chat_list_is_pushed_as_it_ends(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The shell holds its tour on this, so the message that ends the tree is pushed at once; a message that
    only moves the tree on changes nothing a page reads off the list."""
    manager, _store = _seed_manager(broadcaster, tmp_path)
    q = broadcaster.register()
    try:
        chat_id = ChatId(manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True).chat_id)
        pushed_with_the_seed = [listing["is_first_conversation_pending"] for listing in _queued_chat_listings(q)]
        pending_by_step: dict[FirstRunTreeStep | None, bool] = {
            manager.get_first_run_tree_step(chat_id): manager.is_first_conversation_pending()
        }

        for message in (START_IDEAS_LABEL, "Sales, Money, ", "Show me some ideas"):
            manager.advance_first_run_tree(chat_id, message)
            pending_by_step[manager.get_first_run_tree_step(chat_id)] = manager.is_first_conversation_pending()
        pushed_while_in_progress = _queued_chat_listings(q)
        manager.advance_first_run_tree(chat_id, "Something else")
        pending_by_step[manager.get_first_run_tree_step(chat_id)] = manager.is_first_conversation_pending()

        assert pushed_with_the_seed == [True]
        assert pending_by_step == {
            FirstRunTreeStep.START: True,
            FirstRunTreeStep.CATEGORIES: True,
            FirstRunTreeStep.CONNECTORS: True,
            FirstRunTreeStep.IDEAS: True,
            FirstRunTreeStep.DONE: False,
        }
        assert pushed_while_in_progress == []
        assert [listing["is_first_conversation_pending"] for listing in _queued_chat_listings(q)] == [False]
    finally:
        manager.stop()


def test_a_first_run_chat_deleted_while_its_tree_is_in_progress_leaves_no_first_conversation_pending(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    q = broadcaster.register()
    try:
        seeded = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        manager.advance_first_run_tree(ChatId(seeded.chat_id), START_IDEAS_LABEL)
        is_pending_before_the_delete = manager.is_first_conversation_pending()
        _queued_chat_listings(q)

        assert manager.discard_provisional_chat(seeded.chat_id) is True

        assert is_pending_before_the_delete is True
        assert manager.is_first_conversation_pending() is False
        assert [listing["is_first_conversation_pending"] for listing in _queued_chat_listings(q)] == [False]
    finally:
        manager.stop()


def test_a_first_run_chat_that_is_not_listed_leaves_no_first_conversation_pending(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A record can outlive its chat (its agents destroyed outside this app); the tour is not held on one."""
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        seeded = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        with manager._lock:
            del manager._provisional_chats[ChatId(seeded.chat_id)]

        assert manager.get_first_run_tree_step(ChatId(seeded.chat_id)) is FirstRunTreeStep.START
        assert manager.is_first_conversation_pending() is False
    finally:
        manager.stop()


def test_a_waited_launch_of_a_seeded_chat_reports_the_member_agent_it_created(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A seeded chat's first agent has an id of its own, so a waited launch finds it by membership."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        launched = manager.create_chat("", chat_id=seeded.chat_id, message="Let's build something")

        outcome = manager.wait_for_chat_creation(launched.chat_id, timeout=30.0)
    finally:
        manager.stop()

    assert outcome is not None and outcome.is_created is True and outcome.error == ""


def test_a_seeded_chat_whose_launch_failed_is_relaunched_as_the_seeds_successor(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's "Try again" on a seeded chat whose first launch failed: the retry keeps the
    first send it was launched with and, like the first launch, gives the agent a fresh id and a
    place on the record after the seed, so the chat resolves to it once the create lands."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    (signed_in,) = read_index().accounts
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        # The first launch failed: what _run_creation leaves behind when mngr create exits non-zero.
        with manager._lock:
            awaiting = manager._provisional_chats[chat_id]
            manager._provisional_chats[chat_id] = awaiting.model_copy_update(
                to_update(awaiting.field_ref().account_id, signed_in.id),
                to_update(awaiting.field_ref().message, "Let's build something"),
                to_update(awaiting.field_ref().phase, ProvisionalChatPhase.FAILED),
                to_update(awaiting.field_ref().error, "mngr create exited with code 3"),
            )

        with pytest.raises(AgentCreationError, match="keeps the first message"):
            manager.create_chat("", chat_id=seeded.chat_id, account_id=signed_in.id, message="Something else")
        relaunched = manager.create_chat("", chat_id=seeded.chat_id, account_id=signed_in.id)
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )

        assert relaunched.chat_id == seeded.chat_id
        record = store.read(chat_id)
        assert record is not None
        seed, agent = record.agents
        assert agent.seq == 2 and agent.agent_id != seeded.chat_id and agent.ended_at is None
        active = manager.get_active_agent_info(chat_id)
        assert active is not None and active.id == agent.agent_id
        (argv_line,) = argv_log.read_text().splitlines()
        assert f"chat_id={seeded.chat_id}" in argv_line.split() and "chat_seq=2" in argv_line.split()
        assert "Let's" in argv_line and "Something else" not in argv_line
    finally:
        manager.stop()


def _write_gated_mngr_binary(tmp_path: Path, create_exit_code: int = 0) -> tuple[str, Path, Path]:
    """A stand-in ``mngr`` whose create blocks until the returned go-file exists, so the state a
    create leaves while it runs is observable, then exits ``create_exit_code``; every other
    command succeeds at once. Every argv is appended to the returned log."""
    go_path = tmp_path / "mngr-go"
    log_path = tmp_path / "mngr-argv.log"
    script = tmp_path / "fake-mngr"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log_path}"\n'
        f'if [ "$1" = "create" ]; then while [ ! -e "{go_path}" ]; do sleep 0.05; done; exit {create_exit_code}; fi\n'
        "exit 0\n"
    )
    script.chmod(0o755)
    return str(script), go_path, log_path


def test_a_seeded_chats_first_agent_is_the_chats_from_its_create_on_and_never_a_chat_of_its_own(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr lists an agent as soon as it is provisioned, seconds before its create returns, and an
    agent no record names is a chat of its own: the record names the seeded chat's agent from before
    the create, as a handoff names its successor, so that listing puts the chat under the seed's id
    rather than a second chat beside it."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, go_path, _argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id, message="Let's build something")

        # The create is still running: the record already names the agent as the chat's, and
        # the seed is the whole transcript until mngr lists it.
        record = store.read(chat_id)
        assert record is not None
        _seed, agent = record.agents
        assert agent.seq == 2 and agent.ended_at is None
        assert manager.chat_id_of_agent(agent.agent_id) == chat_id
        assert manager.get_provisional_chat(seeded.chat_id) is not None
        assert manager.get_chat_snapshots() == []
        seed_segments = manager.get_chat_segments(chat_id)
        assert seed_segments is not None
        (seed_segment,) = seed_segments
        assert seed_segment.agent.harness is HarnessType.SEED

        # mngr lists the agent mid-create: one chat, under the seed's id, reading both segments.
        listed = _agent_details(
            "Getting-started",
            agent_id=MngrAgentId(agent.agent_id),
            labels={"user_created": "true", "chat_id": seeded.chat_id, "chat_seq": "2"},
        )
        manager._handle_observe_event(make_agent_state_event(listed))
        assert [snapshot.chat_id for snapshot in manager.get_chat_snapshots()] == [chat_id]
        segments = manager.get_chat_segments(chat_id)
        assert segments is not None
        assert [segment.agent.harness for segment in segments] == [HarnessType.SEED, HarnessType.CLAUDE]

        go_path.touch()
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )
        landed = store.read(chat_id)
        assert landed is not None
        assert [entry.agent_id for entry in landed.agents] == [seeded.chat_id, agent.agent_id]
    finally:
        go_path.touch()
        manager.stop()


def test_a_seeded_chats_failed_create_takes_its_agent_back_off_the_record(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create that fails leaves the chat seed-only again, failed and still seeded, so the page's
    "Try again" and its discard find the chat as it was before the launch."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    script = tmp_path / "fake-mngr"
    script.write_text('#!/bin/sh\necho "No provider account is signed in" >&2\nexit 3\n')
    script.chmod(0o755)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=str(script))

    def is_failed() -> bool:
        provisional = manager.get_provisional_chat(seeded.chat_id)
        return provisional is not None and provisional.phase is ProvisionalChatPhase.FAILED

    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id, message="Let's build something")
        wait_until_true(is_failed, 10, "the failed creation")

        failed = manager.get_provisional_chat(seeded.chat_id)
        assert failed is not None
        assert failed.is_seeded and failed.message == "Let's build something"
        record = store.read(chat_id)
        assert record is not None and record.is_seed_only
        assert manager.discard_provisional_chat(seeded.chat_id) is True
        assert store.read(chat_id) is None
    finally:
        manager.stop()


def test_a_seeded_chats_failed_sign_in_launch_leaves_no_seed_pending_on_the_record(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A launch with no message marks the seed as pending for the member it names; when that create fails and
    the member is taken back off the record, the flag goes with it, so the seed-only record does not say a
    conversation waits for an agent it no longer names."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    script = tmp_path / "fake-mngr"
    script.write_text('#!/bin/sh\necho "No provider account is signed in" >&2\nexit 3\n')
    script.chmod(0o755)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=str(script))

    def is_failed() -> bool:
        provisional = manager.get_provisional_chat(seeded.chat_id)
        return provisional is not None and provisional.phase is ProvisionalChatPhase.FAILED

    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id)
        wait_until_true(is_failed, 10, "the failed creation")

        record = store.read(chat_id)
        assert record is not None and record.is_seed_only
        assert record.is_seed_pending is False
    finally:
        manager.stop()


def test_a_seeded_chats_failed_create_destroys_the_agent_mngr_had_already_made(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr lists an agent before its create returns, so a create that fails after provisioning
    leaves one behind that the withdrawn record no longer names: it would be listed as a chat of
    its own, and the retry mints a fresh id, so the failure drops and destroys it, as a handoff's
    retry does with its half-made successor."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)

    def destroys() -> list[str]:
        # The log exists once the fake mngr has run at all, which the create's thread may not have got to yet.
        if not argv_log.exists():
            return []
        return [line for line in argv_log.read_text().splitlines() if line.startswith("destroy ")]

    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())
        chat_id = ChatId(seeded.chat_id)
        manager.create_chat("", chat_id=seeded.chat_id, message="Let's build something")
        record = store.read(chat_id)
        assert record is not None
        _seed, agent = record.agents
        listed = _agent_details(
            "Getting-started",
            agent_id=MngrAgentId(agent.agent_id),
            labels={"user_created": "true", "chat_id": seeded.chat_id, "chat_seq": "2"},
        )
        manager._handle_observe_event(make_agent_state_event(listed))
        assert manager.get_agent_by_id(agent.agent_id) is not None

        go_path.touch()
        # Once before the create's retry, and once when the retry fails too.
        wait_until_true(lambda: len(destroys()) == 2, 10, "the stale agent's destroys")

        assert destroys() == [f"destroy {agent.agent_id} --force"] * 2
        failed = manager.get_provisional_chat(seeded.chat_id)
        assert failed is not None and failed.phase is ProvisionalChatPhase.FAILED
        withdrawn = store.read(chat_id)
        assert withdrawn is not None and withdrawn.is_seed_only
        # Neither the seeded chat (provisional, no agent) nor the orphan is a listed chat.
        assert manager.get_agent_by_id(agent.agent_id) is None
        assert manager.get_chat_snapshots() == []
    finally:
        go_path.touch()
        manager.stop()


_SEED_FIRST_MESSAGE = "/install-app https://github.com/example/pantry"


def _sign_out_of_every_account() -> None:
    for account in read_index().accounts:
        delete_account(account.id)


def _sign_in() -> str:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    return account_id


def _create_lines(argv_log: Path) -> list[str]:
    """The ``mngr create`` calls a recording mngr logged, one line each; none while it has not been run."""
    if not argv_log.exists():
        return []
    return [line for line in argv_log.read_text().splitlines() if line.startswith("create ")]


def _wait_until_launched(manager: AgentManager, chat_id: str) -> None:
    wait_until_true(lambda: manager.get_provisional_chat(chat_id) is None, 10, "the provisional chat's completion")


def test_a_seeds_first_message_is_kept_beside_its_seed_and_waits_while_nothing_is_signed_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workspace created from an app is seeded with the command that sets the app up, before the user has
    signed in to anything: the message is stored with the seed and nothing is launched. The record is the one a
    seed without a message writes, so a chat app from before the field reads it."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=f"  {_SEED_FIRST_MESSAGE}\n")

        record = store.read(ChatId(seeded.chat_id))
        assert record is not None and record.is_seed_only
        assert read_seed_first_message(_seed_files_root(tmp_path) / seeded.chat_id) == _SEED_FIRST_MESSAGE
        plain = manager.seed_chat("Another", _seed_turns())
        plain_record = store.read(ChatId(plain.chat_id))
        assert plain_record is not None
        assert set(record.model_dump()) == set(plain_record.model_dump())
        awaiting = manager.get_provisional_chat(seeded.chat_id)
        assert awaiting is not None and awaiting.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert _create_lines(argv_log) == []
    finally:
        manager.stop()


def test_a_chat_seeded_with_a_first_message_is_launched_at_once_on_the_signed_in_account(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With an account signed in nothing is left to wait for: the seed launches the chat's first agent, whose
    create carries the message as the user's first. A slash command cannot follow the seeded conversation in one
    message, so the conversation stays pending for the first send after it."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        _wait_until_launched(manager, seeded.chat_id)

        record = store.read(ChatId(seeded.chat_id))
        assert record is not None
        _seed, agent = record.agents
        assert agent.seq == 2 and agent.ended_at is None
        assert record.is_seed_pending is True
        (create_line,) = _create_lines(argv_log)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        assert f"chat_id={seeded.chat_id}" in create_line.split()
    finally:
        manager.stop()


def test_a_seeds_first_message_in_words_is_delivered_after_the_seeded_conversation(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first message that is not a command reaches the agent the way the user's first words do: the seeded
    conversation ahead of it, in the one message, with nothing left pending."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message="Set up the pantry app")
        _wait_until_launched(manager, seeded.chat_id)

        (create_line,) = _create_lines(argv_log)
        assert "Wait.. what is honest software?" in create_line
        assert create_line.endswith(f"</{SEED_CONTEXT_TAG}> Set up the pantry app")
        assert _is_seed_pending(store, ChatId(seeded.chat_id)) is False
    finally:
        manager.stop()


def test_a_seeds_first_message_is_sent_by_the_launch_the_sign_in_makes(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing signed in the chat's page asks for a provider, and the sign-in launches the chat with no
    message of its own: that launch is the chat's first, so it sends the seed's message."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        assert _create_lines(argv_log) == []

        manager.create_chat("", chat_id=seeded.chat_id, account_id=_sign_in())
        _wait_until_launched(manager, seeded.chat_id)

        (create_line,) = _create_lines(argv_log)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        record = store.read(ChatId(seeded.chat_id))
        assert record is not None and not record.is_seed_only
    finally:
        manager.stop()


def test_a_seeds_first_message_is_sent_once_across_restarts_of_the_app(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message is on disk beside the seed, so a restart between the seed and the launch keeps it for the
    launch; and it is read only for a chat with no agent yet, so a restart after the launch sends nothing again."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    first, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = first.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
    finally:
        first.stop()
    _sign_in()

    second, _ = _seed_manager(broadcaster, tmp_path, store=store, mngr_binary=mngr_binary)
    try:
        restored = second.get_provisional_chat(seeded.chat_id)
        assert restored is not None and restored.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        second.create_chat("", chat_id=seeded.chat_id)
        _wait_until_launched(second, seeded.chat_id)
    finally:
        second.stop()

    third, _ = _seed_manager(broadcaster, tmp_path, store=store, mngr_binary=mngr_binary)
    try:
        assert third.get_provisional_chat(seeded.chat_id) is None
        with pytest.raises(AgentCreationError, match="not waiting to be launched"):
            third.create_chat("", chat_id=seeded.chat_id)
    finally:
        third.stop()

    (create_line,) = _create_lines(argv_log)
    assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")


def _write_mngr_binary_failing_creates_until_fixed(directory: Path) -> tuple[str, Path, Path]:
    """A stand-in ``mngr`` whose create exits 3 until the returned file exists, and from then on succeeds and
    appends its argv to the returned log, like ``write_recording_mngr_binary``'s."""
    directory.mkdir(parents=True, exist_ok=True)
    fixed_path = directory / "mngr-fixed"
    log_path = directory / "mngr-argv.log"
    script = directory / "fake-mngr"
    script.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "create" ] && [ ! -e "{fixed_path}" ]; then exit 3; fi\n'
        f'printf "%s\\n" "$*" >> "{log_path}"\n'
    )
    script.chmod(0o755)
    return str(script), fixed_path, log_path


def _is_launch_failed(manager: AgentManager, chat_id: str) -> bool:
    provisional = manager.get_provisional_chat(chat_id)
    return provisional is not None and provisional.phase is ProvisionalChatPhase.FAILED


def test_a_seeds_first_message_goes_back_to_wait_when_its_launch_fails_and_the_retry_sends_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create that failed left no agent holding the message: the chat is back to its seed alone, so the page's
    "Try again" sends the message, once, since the failed create never ran a turn."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, fixed_path, argv_log = _write_mngr_binary_failing_creates_until_fixed(tmp_path / "mngr")
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        chat_id = ChatId(seeded.chat_id)
        wait_until_true(lambda: _is_launch_failed(manager, seeded.chat_id), 10, "the failed creation")

        withdrawn = store.read(chat_id)
        assert withdrawn is not None and withdrawn.is_seed_only
        assert _create_lines(argv_log) == []

        fixed_path.touch()
        manager.create_chat("", chat_id=seeded.chat_id)
        _wait_until_launched(manager, seeded.chat_id)

        (create_line,) = _create_lines(argv_log)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        relaunched = store.read(chat_id)
        assert relaunched is not None and len(relaunched.agents) == 2
    finally:
        manager.stop()


def test_a_first_run_seeds_first_message_waits_for_the_provider_page_and_moves_the_tree_once_across_a_retry(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first-run chat is launched by its owner leaving the provider page, not by its seed, and that launch
    sends the seed's first message. The message answers the welcome as the user's own would, once: the retry of
    a create that failed sends it again and moves the tree no further."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, fixed_path, argv_log = _write_mngr_binary_failing_creates_until_fixed(tmp_path / "mngr")
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        turns = (*FIRST_RUN_WELCOME, SeedTurn(role=SeedRole.ASSISTANT, text="The pantry app is installed."))
        seeded = manager.seed_chat("Main", turns, first_message=START_IDEAS_LABEL, is_first_run=True)
        chat_id = ChatId(seeded.chat_id)
        awaiting = manager.get_provisional_chat(seeded.chat_id)
        assert awaiting is not None and awaiting.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.START
        suggestions = manager.get_chat_suggestions(chat_id)
        assert suggestions is not None and suggestions.after_event_id == seed_event_id(chat_id, len(turns) - 1)

        manager.finish_first_run_provider_step()
        wait_until_true(lambda: _is_launch_failed(manager, seeded.chat_id), 10, "the failed creation")
        assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.CATEGORIES
        withdrawn = store.read(chat_id)
        assert withdrawn is not None and withdrawn.is_seed_only

        fixed_path.touch()
        manager.create_chat("", chat_id=seeded.chat_id)
        _wait_until_launched(manager, seeded.chat_id)

        # The stand-in logs the message as it came, so the one create's line runs on over the conversation's.
        assert len(_create_lines(argv_log)) == 1
        logged = argv_log.read_text()
        assert FIRST_RUN_SKILL_PATH in logged and logged.rstrip().endswith(START_IDEAS_LABEL)
        assert manager.get_first_run_tree_step(chat_id) is FirstRunTreeStep.CATEGORIES
    finally:
        manager.stop()


def test_a_seeds_first_message_outlives_a_restart_after_its_launch_failed(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failed chat's retry state is in memory, but the message is on disk beside the seed: after a restart
    the chat awaits its launch again and that launch sends the message."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, fixed_path, argv_log = _write_mngr_binary_failing_creates_until_fixed(tmp_path / "mngr")
    first, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = first.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        wait_until_true(lambda: _is_launch_failed(first, seeded.chat_id), 10, "the failed creation")
    finally:
        first.stop()
    fixed_path.touch()

    second, _ = _seed_manager(broadcaster, tmp_path, store=store, mngr_binary=mngr_binary)
    try:
        restored = second.get_provisional_chat(seeded.chat_id)
        assert restored is not None and restored.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        second.create_chat("", chat_id=seeded.chat_id)
        _wait_until_launched(second, seeded.chat_id)
    finally:
        second.stop()

    (create_line,) = _create_lines(argv_log)
    assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")


_HANDED_OVER_TURN = "**Pantry** is installed in this workspace. Setting it up continues here once you sign in."


def test_a_first_run_chat_nobody_has_sent_to_takes_a_turn_and_a_first_message_handed_to_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The workspace opened its first chat before the installer finished: the chat gains the installer's turn
    after its welcome, with the start suggestions under it, and holds the message for its first launch. A reader
    that held the seed as it was is dropped, and nothing is launched while the provider page is owed."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    evicted: list[str] = []
    manager.set_watcher_eviction_callback(evicted.append)
    try:
        opened = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        chat_id = ChatId(opened.chat_id)
        offered_at_first = manager.get_chat_suggestions(chat_id)
        assert offered_at_first is not None

        taken_by = manager.hand_over_to_first_run_chat(f"  {_HANDED_OVER_TURN}\n", f" {_SEED_FIRST_MESSAGE}\n")

        assert taken_by == opened
        chat_dir = _seed_files_root(tmp_path) / chat_id
        events = read_seed_events(chat_dir)
        assert [event["text"] for event in events] == [*(turn.text for turn in FIRST_RUN_WELCOME), _HANDED_OVER_TURN]
        assert [event["event_id"] for event in events] == [seed_event_id(chat_id, index) for index in range(5)]
        assert events[-1]["type"] == "assistant_message"
        record = store.read(chat_id)
        assert record is not None and record.is_seed_only
        assert record.agents[0].final_event_count == 5
        assert read_seed_first_message(chat_dir) == _SEED_FIRST_MESSAGE
        moved = offered_at_first.model_copy_update(
            to_update(offered_at_first.field_ref().after_event_id, seed_event_id(chat_id, 4))
        )
        assert manager.get_chat_suggestions(chat_id) == moved
        assert manager.get_remembered_suggestions(chat_id) == (moved,)
        assert evicted == [opened.chat_id]
        awaiting = manager.get_provisional_chat(opened.chat_id)
        assert awaiting is not None and awaiting.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert _create_lines(argv_log) == []
    finally:
        manager.stop()


def test_the_first_launch_of_a_first_run_chat_sends_the_message_handed_to_it_and_its_agent_reads_the_turn(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner leaving the provider page launches the chat, and that launch sends the handed-over command as
    the user's own. A command goes bare, so the conversation, the handed-over turn in it, rides the next send."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        opened = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        chat_id = ChatId(opened.chat_id)
        assert manager.hand_over_to_first_run_chat(_HANDED_OVER_TURN, _SEED_FIRST_MESSAGE) is not None

        manager.finish_first_run_provider_step()
        _wait_until_launched(manager, opened.chat_id)

        (create_line,) = _create_lines(argv_log)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        assert f"chat_id={opened.chat_id}" in create_line.split()
        assert _is_seed_pending(store, chat_id) is True
        delivered: list[str] = []
        outcome = manager.carry_pending_seed(
            chat_id, HarnessType.CLAUDE, "What does it do?", _delivering(delivered, SendOutcome.OK)
        )
        assert outcome is SendOutcome.OK
        (carried,) = delivered
        assert _HANDED_OVER_TURN in carried and carried.endswith(f"</{SEED_CONTEXT_TAG}>\nWhat does it do?")
        # The launch took the message: a later handover finds a chat somebody has sent to.
        assert manager.hand_over_to_first_run_chat("Another turn", "/another") is None
        assert len(read_seed_events(_seed_files_root(tmp_path) / chat_id)) == 5
        assert len(_create_lines(argv_log)) == 1
    finally:
        manager.stop()


def test_a_handover_launches_a_first_run_chat_at_once_when_its_owner_has_left_the_provider_page(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An owner who skipped the provider page and signed in elsewhere left nothing for the message to wait on."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        opened = manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True)
        manager.finish_first_run_provider_step()
        assert _create_lines(argv_log) == []
        _sign_in()

        assert manager.hand_over_to_first_run_chat("", _SEED_FIRST_MESSAGE) is not None
        _wait_until_launched(manager, opened.chat_id)

        (create_line,) = _create_lines(argv_log)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        # No turn was handed over, so the seed is the welcome alone.
        assert len(read_seed_events(_seed_files_root(tmp_path) / opened.chat_id)) == len(FIRST_RUN_WELCOME)
    finally:
        manager.stop()


def test_a_handover_is_not_taken_where_there_is_no_first_run_chat_awaiting_its_first_send(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A workspace with no chat, and one whose main chat was seeded on a conversation of a client's own, have no
    first-run chat to take a handover: nothing is written."""
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        assert manager.hand_over_to_first_run_chat(_HANDED_OVER_TURN, _SEED_FIRST_MESSAGE) is None

        seeded = manager.seed_chat("Main", _seed_turns())
        assert manager.hand_over_to_first_run_chat(_HANDED_OVER_TURN, _SEED_FIRST_MESSAGE) is None

        chat_dir = _seed_files_root(tmp_path) / seeded.chat_id
        assert len(read_seed_events(chat_dir)) == len(_seed_turns())
        assert read_seed_first_message(chat_dir) == ""
    finally:
        manager.stop()


def test_the_users_own_first_words_follow_a_seeds_first_message(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user who signed in somewhere other than the chat's own chooser can type before anything has launched
    the chat. Their send is the launch, and the seed's message still goes first: it rides the create, and the
    user's words, which the chat keeps as the launch's own, are delivered through the send path once the agent
    is up. They are the first send after the seed's command, so they carry the seeded conversation it left
    pending."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    delivered: list[tuple[str, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        delivered.append((message_id, text))
        return SendOutcome.OK

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        _sign_in()

        manager.create_chat("", chat_id=seeded.chat_id, message="1", message_id="m-1")

        creating = manager.get_provisional_chat(seeded.chat_id)
        assert creating is not None and creating.phase is ProvisionalChatPhase.CREATING
        assert creating.message == "1"
        assert delivered == []
        go_path.touch()
        _wait_until_launched(manager, seeded.chat_id)
        wait_until_true(lambda: len(delivered) == 1, 10, "the held send's delivery")

        (create_line,) = _create_lines(argv_log)
        assert create_line.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        ((message_id, carried),) = delivered
        assert message_id == "m-1"
        assert carried.startswith(f"<{SEED_CONTEXT_TAG}>") and carried.endswith(f"</{SEED_CONTEXT_TAG}>\n1")
        assert "Wait.. what is honest software?" in carried
        wait_until_true(
            lambda: _is_seed_pending(store, ChatId(seeded.chat_id)) is False, 10, "the seed marked as delivered"
        )
    finally:
        go_path.touch()
        manager.stop()


def test_a_seeds_first_message_follows_a_create_that_picks_a_model_and_the_users_words_follow_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model picked at the launch is set before the chat's first turn, so nothing rides the create. The seed's
    message is then sent first, under an id of its own, and the user's words after it, carrying the seeded
    conversation the command left pending."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    delivered: list[tuple[str, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        delivered.append((message_id, text))
        return SendOutcome.OK

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        _sign_in()

        manager.create_chat(
            "", chat_id=seeded.chat_id, message="1", message_id="m-1", model_pick=ModelPick(model_id="haiku")
        )
        _wait_until_launched(manager, seeded.chat_id)
        wait_until_true(lambda: len(delivered) == 2, 10, "both deliveries")

        (create_line,) = _create_lines(argv_log)
        assert "--message" not in create_line.split()
        (seed_message_id, seed_message), (user_message_id, carried) = delivered
        assert seed_message == _SEED_FIRST_MESSAGE
        assert seed_message_id not in ("", "m-1")
        assert user_message_id == "m-1"
        assert carried.startswith(f"<{SEED_CONTEXT_TAG}>") and carried.endswith(f"</{SEED_CONTEXT_TAG}>\n1")
        wait_until_true(
            lambda: _is_seed_pending(store, ChatId(seeded.chat_id)) is False, 10, "the seed marked as delivered"
        )
    finally:
        manager.stop()


def test_a_room_launched_on_a_seed_with_a_first_message_is_not_sent_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A room has no agent to act on the message, and words appended to it are a visitor's: the seed's message
    is left where it is."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    _sign_out_of_every_account()
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        manager.create_chat("", chat_id=seeded.chat_id, kind=ChatKind.ROOM)
        _wait_until_launched(manager, seeded.chat_id)

        (create_line,) = _create_lines(argv_log)
        assert "--message" not in create_line.split() and "/install-app" not in create_line
        record = store.read(ChatId(seeded.chat_id))
        assert record is not None and record.agents[-1].harness is HarnessType.ROOM
    finally:
        manager.stop()


def test_a_handoff_of_a_chat_that_sent_its_seeds_first_message_does_not_send_it_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's second agent is a successor, not a first launch: its create and its prompt carry the handoff
    and the message that asked for it, never the message the seed had the first agent sent."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    manager.note_agent_list_known()
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns(), first_message=_SEED_FIRST_MESSAGE)
        chat_id = ChatId(seeded.chat_id)
        _wait_until_launched(manager, seeded.chat_id)
        assert len(_create_lines(argv_log)) == 1

        manager.begin_handoff(chat_id, _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        record = _wait_until_settled(store, chat_id)

        assert [entry.harness for entry in record.agents] == [HarnessType.SEED, HarnessType.CLAUDE, HarnessType.CODEX]
        first_create, successor_create = _create_lines(argv_log)
        assert first_create.endswith(f"--message {_SEED_FIRST_MESSAGE}")
        assert "/install-app" not in successor_create
        assert all("/install-app" not in text for _agent, text, _message_id in sent)
    finally:
        manager.stop()


def test_seed_chat_checks_its_title_like_a_launch_checks_a_requested_name(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A title the first send's ``mngr create`` could not use is refused here, with nothing seeded."""
    manager, store = _seed_manager(broadcaster, tmp_path)
    try:
        with pytest.raises(AgentCreationError, match="no usable characters"):
            manager.seed_chat("!!!", _seed_turns())
        manager.seed_chat("Getting started", _seed_turns())
        with pytest.raises(AgentNameConflictError, match="already exists"):
            manager.seed_chat("getting-started", _seed_turns())
        assert [proto.name for proto in manager.get_provisional_chats()] == ["Getting started"]
        assert len(store.read_all()) == 1
    finally:
        manager.stop()


def test_discarding_a_seeded_chat_drops_its_record_with_it(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    manager, store = _seed_manager(broadcaster, tmp_path)
    try:
        seeded = manager.seed_chat("", _seed_turns())
        assert manager.discard_provisional_chat(seeded.chat_id) is True
        assert manager.get_provisional_chat(seeded.chat_id) is None
        assert store.read(ChatId(seeded.chat_id)) is None
        assert manager.get_chat_segments(ChatId(seeded.chat_id)) is None
        assert manager.get_main_chat_id() is None
    finally:
        manager.stop()


def _next_chat_listing(q: queue.Queue[str | None]) -> dict[str, Any]:
    """The next ``chats_updated`` message waiting on ``q``, skipping any other kind."""
    while not q.empty():
        raw = q.get_nowait()
        assert raw is not None
        message = json.loads(raw)
        if message["type"] == "chats_updated":
            return message
    pytest.fail("no chats_updated message was broadcast")


def test_deleting_the_main_chat_moves_it_to_the_chat_messaged_most_recently(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The main chat is a pointer that another chat takes at once when its chat is deleted: the one
    messaged most recently, never a helper another agent started; the move is kept on disk and
    reaches the pages with the chat list."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    main_chat_path = tmp_path / MAIN_CHAT_FILENAME
    stamps = MessageStampStore(path=None)
    stamps.record(ChatId("agent-older"), at=100.0)
    stamps.record(ChatId("agent-newer"), at=200.0)
    stamps.record(ChatId("agent-helper"), at=300.0)
    manager = AgentManager.build(
        broadcaster,
        mngr_binary=mngr_binary,
        message_stamps=stamps,
        main_chat=MainChatStore(path=main_chat_path),
        chat_files_root=tmp_path / "chats",
    )
    try:
        seed_agent_state(manager, "agent-older", name="Chat-1")
        seed_agent_state(manager, "agent-newer", name="Chat-2")
        seed_agent_state(manager, "agent-helper", name="Chat-3", labels={"agent_created": "true"})
        manager.note_agent_list_known()
        assert manager.get_main_chat_id() == ChatId("agent-newer")

        q = broadcaster.register()
        manager.destroy_chat(ChatId("agent-newer"))

        assert _next_chat_listing(q)["main_chat_id"] == "agent-older"
        assert MainChatStore(path=main_chat_path).read() == ChatId("agent-older")
    finally:
        manager.stop()


def test_the_main_chat_is_kept_across_a_restart_and_left_alone_until_the_agent_list_is_read(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    main_chat_path = tmp_path / MAIN_CHAT_FILENAME
    MainChatStore(path=main_chat_path).write(ChatId("agent-starred"))
    manager = AgentManager.build(broadcaster, main_chat=MainChatStore(path=main_chat_path))
    try:
        # Nothing is listed yet, which says nothing about whether the starred chat still exists.
        assert manager.get_main_chat_id() == ChatId("agent-starred")
        seed_agent_state(manager, "agent-starred", name="Chat-1")
        seed_agent_state(manager, "agent-other", name="Chat-2")
        manager.note_agent_list_known()
        manager.record_message_sent(ChatId("agent-other"))

        assert manager.get_main_chat_id() == ChatId("agent-starred")
    finally:
        manager.stop()


def test_making_a_chat_the_main_chat_moves_the_star_to_it_and_keeps_it_there(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The user stars a chat by hand: it stays the main chat however recently another was messaged; a helper another
    agent started cannot take the star."""
    stamps = MessageStampStore(path=None)
    stamps.record(ChatId("agent-busy"), at=900.0)
    main_chat_path = tmp_path / MAIN_CHAT_FILENAME
    manager = AgentManager.build(broadcaster, message_stamps=stamps, main_chat=MainChatStore(path=main_chat_path))
    try:
        seed_agent_state(manager, "agent-busy", name="Chat-1")
        seed_agent_state(manager, "agent-quiet", name="Chat-2")
        seed_agent_state(manager, "agent-helper", name="Chat-3", labels={"agent_created": "true"})
        manager.note_agent_list_known()
        assert manager.get_main_chat_id() == ChatId("agent-busy")
        q = broadcaster.register()

        assert manager.make_main_chat(ChatId("agent-quiet")) is True
        assert manager.make_main_chat(ChatId("agent-helper")) is False

        assert _next_chat_listing(q)["main_chat_id"] == "agent-quiet"
        assert manager.get_main_chat_id() == ChatId("agent-quiet")
        assert MainChatStore(path=main_chat_path).read() == ChatId("agent-quiet")
    finally:
        manager.stop()


def test_a_stopped_main_chat_is_started_again_once_and_another_stopped_chat_is_left_alone(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The main chat never sleeps: the chat-list push that shows it stopped starts it, without a resume prompt, and
    reflects it as alive; a stopped chat that is not the main chat stays stopped."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, keeps_main_chat_awake=True)
    try:
        seed_agent_state(manager, "agent-main", name="Main", state="STOPPED")
        seed_agent_state(manager, "agent-other", name="Chat-2", state="STOPPED")
        manager.note_agent_list_known()
        assert manager.make_main_chat(ChatId("agent-main")) is True

        wait_until_true(
            lambda: _agent_state(manager, "agent-main") != "STOPPED",
            10,
            "the main chat's agent to be reflected as started",
        )
    finally:
        manager.stop()

    assert argv_log.read_text().splitlines() == ["start Main --no-resume"]
    assert _agent_state(manager, "agent-other") == "STOPPED"


def test_a_main_chat_that_does_not_start_is_not_tried_again_on_every_push(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    argv_log = tmp_path / "mngr-argv.log"
    failing_mngr = tmp_path / "failing-mngr"
    failing_mngr.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$*" >> "{argv_log}"\nexit 1\n')
    failing_mngr.chmod(0o755)
    manager = AgentManager.build(broadcaster, mngr_binary=str(failing_mngr), keeps_main_chat_awake=True)
    try:
        seed_agent_state(manager, "agent-main", name="Main", state="STOPPED")
        manager.note_agent_list_known()
        manager.make_main_chat(ChatId("agent-main"))
        wait_until_true(lambda: argv_log.exists(), 10, "the first start of the main chat's agent")

        manager.make_main_chat(ChatId("agent-main"))
        manager.make_main_chat(ChatId("agent-main"))
    finally:
        manager.stop()

    assert argv_log.read_text().splitlines() == ["start Main --no-resume"]
    assert _agent_state(manager, "agent-main") == "STOPPED"


def _agent_state(manager: AgentManager, agent_id: str) -> str:
    agent = manager.get_agent_by_id(agent_id)
    assert agent is not None
    return agent.state


def test_a_manager_not_asked_to_keep_the_main_chat_awake_starts_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    try:
        seed_agent_state(manager, "agent-main", name="Main", state="STOPPED")
        manager.note_agent_list_known()
        assert manager.make_main_chat(ChatId("agent-main")) is True
    finally:
        manager.stop()

    assert not argv_log.exists()


def test_with_no_chat_left_the_chat_the_list_opens_becomes_the_main_chat(broadcaster: WebSocketBroadcaster) -> None:
    manager = AgentManager.build(broadcaster)
    manager.note_agent_list_known()
    try:
        assert manager.get_main_chat_id() is None
        q = broadcaster.register()

        opened = manager.awaiting_chat_for_empty_list()

        assert _next_chat_listing(q)["main_chat_id"] == opened.chat_id
        assert manager.get_main_chat_id() == opened.chat_id
    finally:
        manager.stop()


def _upgrading_manager(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    store: InMemoryChatRecordStore,
    message_stamps: MessageStampStore | None = None,
    is_secondary: bool = False,
) -> AgentManager:
    """A manager with its main chat on disk, as the chat app builds one."""
    return AgentManager.build(
        broadcaster,
        message_stamps=message_stamps,
        main_chat=MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME),
        chat_record_store=store,
        chat_files_root=_seed_files_root(tmp_path),
        is_secondary=is_secondary,
    )


def _seed_older_apps_welcome_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, store: InMemoryChatRecordStore
) -> CreatedChat:
    """The "Welcome" chat an older Mind app seeded, before there was a main chat."""
    older_app = AgentManager.build(broadcaster, chat_record_store=store, chat_files_root=_seed_files_root(tmp_path))
    try:
        return older_app.seed_chat("Welcome", _seed_turns())
    finally:
        older_app.stop()


def _main_chat_records(store: InMemoryChatRecordStore) -> list[ChatRecord]:
    return [record for record in store.read_all().values() if record.seed_title == MAIN_CHAT_NAME]


def test_a_workspace_with_chats_but_no_main_chat_opens_a_new_main_chat_ahead_of_its_update_and_welcome_chats(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A workspace from before there was a main chat, whose update just ran in a chat of its own, opens a
    seeded "Main" chat on the introduction when the agent list is first read, and that chat is the main
    chat: not the update chat messaged last, nor an older app's welcome chat. A restart opens no other."""
    store = InMemoryChatRecordStore()
    welcome = _seed_older_apps_welcome_chat(broadcaster, tmp_path, store)
    other = _agent_details("Chat-1", labels={"user_created": "true"})
    update = _agent_details("Update-to-v0-9-0", labels={"display_name": "Update to v0.9.0"})
    stamps = MessageStampStore(path=None)
    stamps.record(ChatId(str(other.id)), at=100.0)
    stamps.record(ChatId(str(update.id)), at=200.0)

    manager = _upgrading_manager(broadcaster, tmp_path, store, message_stamps=stamps)
    try:
        q = broadcaster.register()
        manager._handle_observe_event(make_full_agent_state_event([other, update]))

        main_id = manager.get_main_chat_id()
        assert main_id is not None
        assert main_id not in {welcome.chat_id, str(other.id), str(update.id)}
        main = manager.get_provisional_chat(main_id)
        assert main is not None and main.name == MAIN_CHAT_NAME and main.is_seeded
        events = read_seed_events(_seed_files_root(tmp_path) / main_id)
        assert [event["text"] for event in events] == [turn.text for turn in MAIN_CHAT_INTRODUCTION]
        assert _next_chat_listing(q)["main_chat_id"] == main_id
        assert MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME).read() == main_id

        manager._handle_observe_event(make_full_agent_state_event([other, update]))
        assert len(_main_chat_records(store)) == 1
    finally:
        manager.stop()

    restarted = _upgrading_manager(broadcaster, tmp_path, store, message_stamps=stamps)
    try:
        restarted._handle_observe_event(make_full_agent_state_event([other, update]))
        assert restarted.get_main_chat_id() == main_id
        assert len(_main_chat_records(store)) == 1
    finally:
        restarted.stop()


def test_initial_discovery_of_a_workspace_with_chats_but_no_main_chat_opens_the_new_main_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The live app reads the agent list first through initial discovery, before the observe stream."""
    chat = _agent_details("Chat-1", labels={"user_created": "true"})
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._adopt_initial_listing(
            [
                AgentInfo(
                    id=str(chat.id),
                    name=str(chat.name),
                    state="RUNNING",
                    agent_state_dir=tmp_path / "agent_state",
                    claude_config_dir=tmp_path / "claude_config",
                    labels=dict(chat.labels),
                )
            ]
        )

        main_id = manager.get_main_chat_id()
        assert main_id is not None and main_id != str(chat.id)
        assert MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME).read() == main_id

        manager._handle_observe_event(make_full_agent_state_event([chat]))
        assert manager.get_main_chat_id() == main_id
        assert len(_main_chat_records(store)) == 1
    finally:
        manager.stop()


def test_a_new_workspace_opens_no_main_chat_of_its_own_and_its_first_chat_takes_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_full_agent_state_event([]))
        assert manager.get_main_chat_id() is None
        first = _agent_details("Chat-1", labels={"user_created": "true"})

        manager._handle_observe_event(make_agent_state_event(first))

        assert manager.get_main_chat_id() == ChatId(str(first.id))
        assert store.read_all() == {}
    finally:
        manager.stop()


def test_a_new_workspaces_welcome_chat_is_its_main_chat_and_no_other_opens(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The welcome chat is opened only once the agent list is known, which is when the upgrade check has already
    run on a workspace with no chats; the welcome chat seeded after it is the main chat, on disk at once."""
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_full_agent_state_event([]))

        welcome = manager.seed_chat("Main", _seed_turns())

        assert MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME).read() == welcome.chat_id
        assert manager.get_main_chat_id() == welcome.chat_id
        assert len(_main_chat_records(store)) == 1
    finally:
        manager.stop()


def test_a_welcome_seed_stopped_before_its_files_are_written_leaves_the_main_chat_recorded(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The welcome chat is recorded as the main chat before its seed is written, so a seed that never finished
    leaves no workspace that looks like one from before there was a main chat."""
    _seed_files_root(tmp_path).write_text("not a folder")
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_full_agent_state_event([]))
        with pytest.raises(OSError):
            manager.seed_chat("Main", _seed_turns())
    finally:
        manager.stop()
    assert MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME).read() is not None

    _seed_files_root(tmp_path).unlink()
    first = _agent_details("Chat-1", labels={"user_created": "true"})
    restarted = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        restarted._handle_observe_event(make_full_agent_state_event([first]))

        assert restarted.get_main_chat_id() == ChatId(str(first.id))
        assert store.read_all() == {}
    finally:
        restarted.stop()


def test_a_main_chat_left_by_an_opening_stopped_part_way_is_made_the_main_chat_rather_than_opened_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The upgrade writes its chat before ``main_chat.json``; a chat app stopped between the two leaves a seeded
    "Main" chat and no main chat file, and the next start makes that chat the main chat, not the older app's
    welcome chat seeded before it."""
    store = InMemoryChatRecordStore()
    _seed_older_apps_welcome_chat(broadcaster, tmp_path, store)
    interrupted = AgentManager.build(broadcaster, chat_record_store=store, chat_files_root=_seed_files_root(tmp_path))
    try:
        left = interrupted.seed_chat(MAIN_CHAT_NAME, MAIN_CHAT_INTRODUCTION)
    finally:
        interrupted.stop()
    other = _agent_details("Chat-1", labels={"user_created": "true"})
    update = _agent_details("Update-to-v0-9-0", labels={"display_name": "Update to v0.9.0"})
    stamps = MessageStampStore(path=None)
    stamps.record(ChatId(str(update.id)), at=200.0)
    manager = _upgrading_manager(broadcaster, tmp_path, store, message_stamps=stamps)
    try:
        manager._handle_observe_event(make_full_agent_state_event([other, update]))

        assert manager.get_main_chat_id() == left.chat_id
        assert MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME).read() == left.chat_id
        assert len(_main_chat_records(store)) == 1
    finally:
        manager.stop()


def test_a_secondary_chat_app_opens_no_main_chat_for_a_workspace_from_before_there_was_one(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    chat = _agent_details("Chat-1", labels={"user_created": "true"})
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store, is_secondary=True)
    try:
        manager._handle_observe_event(make_full_agent_state_event([chat]))

        assert manager.get_main_chat_id() == ChatId(str(chat.id))
        assert store.read_all() == {}
    finally:
        manager.stop()


def test_an_agent_event_before_the_agent_list_is_known_leaves_the_new_main_chat_for_the_full_list(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    gone = _agent_details("Chat-9", labels={"user_created": "true"})
    other = _agent_details("Chat-1", labels={"user_created": "true"})
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_agent_removed_event(gone.id, gone.name, gone.host.id))
        assert manager.get_main_chat_id() is None

        manager._handle_observe_event(make_full_agent_state_event([other]))

        main_id = manager.get_main_chat_id()
        assert main_id is not None and main_id != str(other.id)
        assert len(_main_chat_records(store)) == 1
    finally:
        manager.stop()


def test_a_workspace_whose_main_chat_is_recorded_opens_no_new_one(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    starred = _agent_details("Chat-1", labels={"user_created": "true"})
    MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME).write(ChatId(str(starred.id)))
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_full_agent_state_event([starred]))

        assert manager.get_main_chat_id() == ChatId(str(starred.id))
        assert store.read_all() == {}
    finally:
        manager.stop()


def test_a_workspace_that_lost_every_chat_after_having_a_main_chat_opens_no_new_one(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Deleting the last chat leaves the main chat file naming none; a chat made later (by a bare ``mngr create``
    while this app was down) is not a workspace from before there was a main chat."""
    earlier = MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME)
    earlier.write(ChatId("agent-" + "1" * 32))
    earlier.write(None)
    later = _agent_details("Chat-1", labels={"user_created": "true"})
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_full_agent_state_event([later]))

        assert manager.get_main_chat_id() == ChatId(str(later.id))
        assert store.read_all() == {}
    finally:
        manager.stop()


def test_a_workspace_with_a_chat_already_named_main_opens_no_new_one_and_falls_back_to_the_latest_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    named_main = _agent_details("Main", labels={"user_created": "true"})
    latest = _agent_details("Chat-2", labels={"user_created": "true"})
    stamps = MessageStampStore(path=None)
    stamps.record(ChatId(str(named_main.id)), at=100.0)
    stamps.record(ChatId(str(latest.id)), at=200.0)
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store, message_stamps=stamps)
    try:
        manager._handle_observe_event(make_full_agent_state_event([named_main, latest]))

        assert manager.get_main_chat_id() == ChatId(str(latest.id))
        assert store.read_all() == {}
    finally:
        manager.stop()


def test_a_chat_made_main_before_the_agent_list_is_read_keeps_it_and_opens_no_new_one(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    store = InMemoryChatRecordStore()
    welcome = _seed_older_apps_welcome_chat(broadcaster, tmp_path, store)
    other = _agent_details("Chat-1", labels={"user_created": "true"})
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        assert manager.make_main_chat(welcome.chat_id)

        manager._handle_observe_event(make_full_agent_state_event([other]))

        assert manager.get_main_chat_id() == welcome.chat_id
        assert _main_chat_records(store) == []
    finally:
        manager.stop()


def test_a_main_chat_that_cannot_be_written_leaves_the_agent_list_read_and_falls_back_to_the_latest_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    _seed_files_root(tmp_path).write_text("not a folder")
    latest = _agent_details("Chat-1", labels={"user_created": "true"})
    store = InMemoryChatRecordStore()
    manager = _upgrading_manager(broadcaster, tmp_path, store)
    try:
        manager._handle_observe_event(make_full_agent_state_event([latest]))

        assert manager.is_agent_list_known()
        assert manager.get_main_chat_id() == ChatId(str(latest.id))
        assert store.read_all() == {}
    finally:
        manager.stop()


def test_a_seeded_chat_waiting_for_its_first_send_takes_a_new_name_and_keeps_it_across_a_restart(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Renaming the main chat before its first message renames the chat its first agent will be created as; the
    name is on its record, so a restart keeps it, and it is the user's name, so the first message does not replace it."""
    first, store = _seed_manager(broadcaster, tmp_path)
    try:
        seeded = first.seed_chat("Main", _seed_turns())
        first.rename_chat(seeded.chat_id, "Planning")
        renamed = first.get_provisional_chat(seeded.chat_id)
        assert renamed is not None and renamed.name == "Planning"
        assert not first.has_placeholder_name(ChatId(seeded.chat_id))
    finally:
        first.stop()

    second, _ = _seed_manager(broadcaster, tmp_path, store=store)
    try:
        restored = second.get_provisional_chat(seeded.chat_id)
        assert restored is not None and restored.name == "Planning"
    finally:
        second.stop()


def test_a_chat_that_is_not_an_agent_yet_refuses_a_taken_name_and_takes_a_rename_while_it_is_created(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        seeded = manager.seed_chat("Main", _seed_turns())
        seed_agent_state(manager, "agent-other", name="Taken")
        with pytest.raises(AgentNameConflictError):
            manager.rename_chat(seeded.chat_id, "Taken")
        with manager._lock:
            waiting = manager._provisional_chats[ChatId(seeded.chat_id)]
            manager._provisional_chats[ChatId(seeded.chat_id)] = waiting.model_copy_update(
                to_update(waiting.field_ref().phase, ProvisionalChatPhase.CREATING)
            )
        manager.rename_chat(seeded.chat_id, "Planning")
        renamed = manager.get_provisional_chat(seeded.chat_id)
        assert renamed is not None and renamed.name == "Planning"
    finally:
        manager.stop()


def test_a_build_restores_the_seeded_chats_still_awaiting_their_first_send(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The seed's record is on disk, so a restart of this app lists the chat again, awaiting the user."""
    first, store = _seed_manager(broadcaster, tmp_path)
    try:
        seeded = first.seed_chat("Getting started", _seed_turns())
    finally:
        first.stop()

    reactor = AutoOpenReactor(ledger=AutoOpenLedger(path=None), shell=FakeShell())
    second, _ = _seed_manager(broadcaster, tmp_path, store=store, auto_open=reactor)
    try:
        restored = second.get_provisional_chat(seeded.chat_id)
        assert restored is not None
        assert restored.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
        assert restored.name == "Getting started" and restored.is_seeded is True
        # Its tab is still owed: nobody was connected to see it before the restart.
        assert reactor.pending_chat_ids() == {ChatId(seeded.chat_id)}
    finally:
        second.stop()

    # A tab the ledger says was delivered is not popped again by a restart.
    delivered_ledger = AutoOpenLedger(path=None)
    delivered_ledger.mark_delivered(ChatId(seeded.chat_id))
    delivered_reactor = AutoOpenReactor(ledger=delivered_ledger, shell=FakeShell())
    third, _ = _seed_manager(broadcaster, tmp_path, store=store, auto_open=delivered_reactor)
    try:
        assert third.get_provisional_chat(seeded.chat_id) is not None
        assert delivered_reactor.pending_chat_ids() == set()
    finally:
        third.stop()


def test_create_chat_relaunches_a_failed_chat_under_its_id_and_name(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """The page's "Try again": the failed record is launched again on its account, keeping the id
    the tab was docked under and the name it was minted with, with its reason cleared. The
    record is read off the push the launch sends before its create thread runs (the fake
    ``mngr`` of this fixture fails at once, which would settle it again)."""
    # The account the conftest signed in: what the failed record binds to and the retry names.
    (signed_in,) = read_index().accounts
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1", account_id=signed_in.id)
    q = broadcaster.register()

    created = agent_manager.create_chat("", chat_id="failed-1", account_id=failed.account_id)
    agent_manager.stop()

    assert created.chat_id == "failed-1"
    assert created.display_name == "Chat 1"
    raw = q.get_nowait()
    assert raw is not None
    assert json.loads(raw) == {
        "type": "provisional_chat_created",
        "chat_id": "failed-1",
        "name": "Chat 1",
        "project_id": "",
        "account_id": signed_in.id,
        "message": "",
        "labels": {},
        "phase": "creating",
        "error": None,
        "is_seeded": False,
        "held_sends": [],
        "model_pick": None,
        "kind": "agent",
    }
    assert [proto.chat_id for proto in agent_manager.get_provisional_chats()] == ["failed-1"]


def test_create_chat_relaunches_a_failed_chat_with_the_sends_it_kept(agent_manager: AgentManager) -> None:
    """Try again delivers what the failed attempt held, once this create lands."""
    (signed_in,) = read_index().accounts
    failed = seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1", account_id=signed_in.id)
    held = HeldSend(
        message_id="m-1", text="kept", origin=HeldSendOrigin.CLIENT, received_at=datetime.now(timezone.utc)
    )
    with agent_manager._lock:
        agent_manager._provisional_chats[ChatId("failed-1")] = failed.model_copy_update(
            to_update(failed.field_ref().held_sends, (held,))
        )

    agent_manager.create_chat("", chat_id="failed-1", account_id=signed_in.id)
    relaunched = agent_manager.get_provisional_chat("failed-1")
    agent_manager.stop()

    assert relaunched is not None
    assert [entry.text for entry in relaunched.held_sends] == ["kept"]


def test_create_chat_relaunches_a_failed_chat_on_the_terms_it_was_minted_with(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """A chat whose create failed is retried from the page with the labels it was minted with
    (``auto_open``, say); the record carries them like the message."""
    (signed_in,) = read_index().accounts
    seed_failed_chat(
        agent_manager,
        ChatId("failed-2"),
        "update-self-1a2b3c",
        account_id=signed_in.id,
        message="/update-self",
        labels={"auto_open": "true"},
    )
    q = broadcaster.register()

    agent_manager.create_chat("", chat_id="failed-2", account_id=signed_in.id)
    agent_manager.stop()

    raw = q.get_nowait()
    assert raw is not None
    pushed = json.loads(raw)
    assert pushed["phase"] == "creating"
    assert pushed["labels"] == {"auto_open": "true"}
    assert pushed["message"] == "/update-self"


def test_create_chat_refuses_a_callers_autocompact_label(agent_manager: AgentManager) -> None:
    """The chat's idle compaction setting is the app's to label, from the chat's folder."""
    with pytest.raises(AgentCreationError, match="autocompact"):
        agent_manager.create_chat("", labels={"autocompact": "off"})


def test_create_chat_refuses_a_label_the_app_sets_itself(agent_manager: AgentManager) -> None:
    """``display_name`` and ``account`` are what the app derives the chat's identity and binding
    from; a caller restating them would make the argv carry two answers."""
    with pytest.raises(AgentCreationError, match="display_name"):
        agent_manager.create_chat("x", labels={"display_name": "other", "auto_open": "true"})
    assert agent_manager.get_provisional_chats() == []


def test_neither_a_create_nor_a_recipe_may_name_the_recurrence_an_agent_belongs_to(
    agent_manager: AgentManager,
) -> None:
    """The chat app sets ``recurrence_id`` and ``recurrence_seq`` itself, and a handoff passes them on, so a caller's
    label would make an ordinary chat read as recurring, or an agent read as another recurrence's."""
    for key, value in ((RECURRENCE_ID_LABEL_KEY, "recurrence-agent-123"), (RECURRENCE_SEQ_LABEL_KEY, "2")):
        with pytest.raises(AgentCreationError, match=key):
            agent_manager.create_chat("x", labels={key: value})
        with pytest.raises(InvalidRecurrenceRequestError, match=key):
            agent_manager.new_recurrence(_DIGEST_KEY, _digest_call(labels={"routine": "morning-digest", key: value}))
    assert agent_manager.get_provisional_chats() == []


def test_create_chat_refuses_labels_beside_a_minted_id(agent_manager: AgentManager) -> None:
    (signed_in,) = read_index().accounts
    seed_failed_chat(agent_manager, ChatId("failed-3"), "Chat 1", account_id=signed_in.id)
    with pytest.raises(AgentCreationError, match="relabel"):
        agent_manager.create_chat("", chat_id="failed-3", labels={"auto_open": "true"})


def _write_flaky_create_mngr_binary(tmp_path: Path, failed_creates: int) -> tuple[str, Path]:
    """A stand-in ``mngr`` whose first ``failed_creates`` creates exit 1 and the rest succeed;
    every other command succeeds. Every argv is appended to the returned log."""
    log_path = tmp_path / "mngr-argv.log"
    count_path = tmp_path / "mngr-creates"
    script = tmp_path / "fake-mngr"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$1 $3" >> "{log_path}"\n'
        'if [ "$1" = "create" ]; then\n'
        f'    echo x >> "{count_path}"\n'
        f'    [ "$(wc -l < "{count_path}")" -gt {failed_creates} ] || exit 1\n'
        "fi\n"
        "exit 0\n"
    )
    script.chmod(0o755)
    return str(script), log_path


def test_a_failed_create_syncs_the_venv_and_is_retried_once(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale venv is the one cause of a failed create the workspace can fix itself, so the user
    sees a failure only if the create fails again after a sync. What the first attempt left under
    the chat's id is destroyed first, since mngr refuses an id still in use."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    uv_log = put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, argv_log = _write_flaky_create_mngr_binary(tmp_path, failed_creates=1)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    try:
        created = manager.create_chat("Second try")
        outcome = manager.wait_for_chat_creation(created.chat_id, timeout=30.0)
    finally:
        manager.stop()

    assert outcome is not None and outcome.is_created
    assert uv_log.read_text().splitlines() == ["sync --all-packages --frozen"]
    assert argv_log.read_text().splitlines() == ["create --id", "destroy --force", "create --id"]


def test_a_create_that_fails_again_after_the_sync_reports_the_failure(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, argv_log = _write_flaky_create_mngr_binary(tmp_path, failed_creates=2)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    try:
        created = manager.create_chat("Doomed chat")
        outcome = manager.wait_for_chat_creation(created.chat_id, timeout=30.0)
    finally:
        manager.stop()

    assert outcome is not None and not outcome.is_created
    assert outcome.error.startswith("mngr create exited with code 1")
    assert [line.split()[0] for line in argv_log.read_text().splitlines()] == ["create", "destroy", "create"]


def test_a_waited_create_reports_the_failure_the_record_holds(
    broadcaster: WebSocketBroadcaster,
    git_work_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    false_binary: str,
) -> None:
    """A caller that waits on the create learns how it ended without polling: the reason is the
    one the provisional record keeps for the page, and a chat never created here is unknown."""
    monkeypatch.setenv("MNGR_AGENT_ID", "test-agent-id")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(git_work_dir))
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary, chat_files_root=tmp_path / "chats")
    try:
        created = manager.create_chat("Doomed chat")

        outcome = manager.wait_for_chat_creation(created.chat_id, timeout=30.0)

        assert outcome is not None
        assert outcome.is_created is False
        assert outcome.error.startswith("mngr create exited with code 1")
        failed = manager.get_provisional_chat(created.chat_id)
        assert failed is not None and failed.phase is ProvisionalChatPhase.FAILED
        assert manager.wait_for_chat_creation(ChatId("never-created"), timeout=0.0) is None
        # The settled event is dropped once waited on; the record it settled stays for the page.
        assert manager.wait_for_chat_creation(created.chat_id, timeout=0.0) is None
        assert manager.get_provisional_chat(created.chat_id) is not None
    finally:
        manager.stop()


def test_a_waited_create_answers_once_the_agent_is_listed_with_the_callers_labels(
    broadcaster: WebSocketBroadcaster,
    git_work_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    true_binary: str,
) -> None:
    monkeypatch.setenv("MNGR_AGENT_ID", "test-agent-id")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(git_work_dir))
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary, chat_files_root=tmp_path / "chats")
    try:
        created = manager.create_chat("Assist chat", labels={"auto_open": "true", "assist": "true"})

        outcome = manager.wait_for_chat_creation(created.chat_id, timeout=30.0)

        assert outcome is not None and outcome.is_created is True and outcome.error == ""
        agent = manager.get_agent_by_id(created.chat_id)
        assert agent is not None
        # The pre-observe state carries the caller's labels beside the app's own, as the
        # observed agent will.
        assert agent.labels["auto_open"] == "true"
        assert agent.labels["assist"] == "true"
        assert agent.labels["user_created"] == "true"
    finally:
        manager.stop()


def test_discard_provisional_chat_drops_a_failed_chat(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1")
    q = broadcaster.register()

    assert agent_manager.discard_provisional_chat("failed-1") is True

    assert agent_manager.get_provisional_chat("failed-1") is None
    raw = q.get_nowait()
    assert raw is not None
    assert json.loads(raw) == {
        "type": "provisional_chat_completed",
        "chat_id": "failed-1",
        "success": False,
        "error": None,
    }


def test_discard_provisional_chat_drops_a_create_in_flight_at_once_and_leaves_an_unknown_id_alone(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    _seed_creating_chat(agent_manager, ChatId("proto-1"), "Chat 9")
    q = broadcaster.register()

    assert agent_manager.discard_provisional_chat("never-minted") is False
    assert q.empty()
    assert agent_manager.discard_provisional_chat("proto-1") is True

    assert agent_manager.get_provisional_chats() == []
    completed = json.loads(q.get_nowait() or "")
    assert completed == {"type": "provisional_chat_completed", "chat_id": "proto-1", "success": False, "error": None}


def test_a_chat_deleted_while_it_is_created_has_its_agent_destroyed_as_the_create_lands(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    go_path.touch()
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        _seed_creating_chat(manager, ChatId("test-id"), "Chat 1")
        manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-1", "never sent", HeldSendOrigin.CLIENT)
        assert manager.discard_provisional_chat("test-id") is True
        q = broadcaster.register()

        manager._run_creation(
            ChatId("test-id"), "test-id", "test-agent", [mngr_binary, "create"], tmp_path, {}, HarnessType.CLAUDE
        )

        assert "destroy test-id --force" in argv_log.read_text().splitlines()
        assert manager.get_agent_by_id("test-id") is None
        assert manager.get_chat_snapshots() == []
        assert manager.get_provisional_chat("test-id") is None
        pushed = []
        while not q.empty():
            raw = q.get_nowait()
            assert raw is not None
            pushed.append(json.loads(raw))
        assert {"type": "provisional_chat_completed", "chat_id": "test-id", "success": False, "error": None} in pushed
    finally:
        manager.stop()


def test_stop_without_start(agent_manager: AgentManager) -> None:
    """Stopping an agent manager that was never started is safe."""
    agent_manager.stop()


def test_agent_state_event_adds_agent(agent_manager: AgentManager, broadcaster: WebSocketBroadcaster) -> None:
    """An AGENT_STATE event for a new agent updates the agent list and broadcasts."""
    q = broadcaster.register()

    test_agent_id = MngrAgentId()
    agent = _agent_details("discovered-agent", agent_id=test_agent_id, labels={"user_created": "true"})

    agent_manager._handle_observe_event(make_agent_state_event(agent))

    agents = agent_manager.get_agents()
    assert len(agents) == 1
    assert agents[0].id == str(test_agent_id)
    assert agents[0].name == "discovered-agent"

    raw = q.get_nowait()
    assert raw is not None
    msg = json.loads(raw)
    assert msg["type"] == "chats_updated"


def test_agent_removed_event_removes_agent(agent_manager: AgentManager, broadcaster: WebSocketBroadcaster) -> None:
    """An AGENT_REMOVED event removes the agent from the tracked list and broadcasts."""
    test_agent_id = MngrAgentId()
    str_id = str(test_agent_id)
    q = broadcaster.register()

    agent = _agent_details("doomed", agent_id=test_agent_id)
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    assert len(agent_manager.get_agents()) == 1

    q.get_nowait()

    agent_manager._handle_observe_event(make_agent_removed_event(agent.id, agent.name, agent.host.id))

    agents = agent_manager.get_agents()
    assert len(agents) == 0

    raw = q.get_nowait()
    assert raw is not None
    msg = json.loads(raw)
    assert msg["type"] == "chats_updated"
    assert str_id not in [chat["chat_id"] for chat in msg["chats"]]


def _full_snapshot_with_agent(name: str) -> tuple[MngrAgentId, HostId, AgentDetails]:
    agent = _agent_details(name)
    return agent.id, agent.host.id, agent


def test_full_snapshot_populates_agent_locations(agent_manager: AgentManager) -> None:
    """A snapshot records each agent's routing location (id/host/provider) so messaging skips discovery."""
    agent_id, host_id, agent = _full_snapshot_with_agent("locatable")
    agent_manager._handle_observe_event(make_full_agent_state_event([agent]))

    matches = agent_manager.get_agent_matches_by_id(str(agent_id))
    assert len(matches) == 1
    match = matches[0]
    assert str(match.agent_id) == str(agent_id)
    assert str(match.agent_name) == "locatable"
    assert str(match.host_id) == str(host_id)
    assert str(match.provider_name) == "local"

    assert agent_manager.get_agent_matches_by_id("agent-does-not-exist") == []


def test_agent_location_dropped_when_absent_from_snapshot(agent_manager: AgentManager) -> None:
    """An agent missing from a later snapshot loses its cached location."""
    agent_id, _host_id, agent = _full_snapshot_with_agent("ephemeral")
    agent_manager._handle_observe_event(make_full_agent_state_event([agent]))
    assert len(agent_manager.get_agent_matches_by_id(str(agent_id))) == 1

    agent_manager._handle_observe_event(make_full_agent_state_event([]))
    assert agent_manager.get_agent_matches_by_id(str(agent_id)) == []


def test_get_agent_matches_by_id_disambiguates_shared_name(agent_manager: AgentManager) -> None:
    """Two agents sharing a name on different hosts are each retrievable by their own id."""
    host_a, host_b = HostId(), HostId()
    agent_a = _agent_details("twin", host_id=host_a)
    agent_b = _agent_details("twin", host_id=host_b)
    agent_manager._handle_observe_event(make_full_agent_state_event([agent_a, agent_b]))

    matches_a = agent_manager.get_agent_matches_by_id(str(agent_a.id))
    matches_b = agent_manager.get_agent_matches_by_id(str(agent_b.id))
    assert len(matches_a) == 1 and str(matches_a[0].host_id) == str(host_a)
    assert len(matches_b) == 1 and str(matches_b[0].host_id) == str(host_b)


def test_agent_location_updates_when_host_changes(agent_manager: AgentManager) -> None:
    """A later snapshot relocating an agent (new host_id) replaces its cached location."""
    agent_id = MngrAgentId()
    host_a, host_b = HostId(), HostId()
    agent_manager._handle_observe_event(
        make_full_agent_state_event([_agent_details("mover", agent_id=agent_id, host_id=host_a)])
    )
    assert str(agent_manager.get_agent_matches_by_id(str(agent_id))[0].host_id) == str(host_a)

    agent_manager._handle_observe_event(
        make_full_agent_state_event([_agent_details("mover", agent_id=agent_id, host_id=host_b)])
    )
    matches = agent_manager.get_agent_matches_by_id(str(agent_id))
    assert len(matches) == 1
    assert str(matches[0].host_id) == str(host_b)


def test_remove_agent_drops_location(agent_manager: AgentManager) -> None:
    """remove_agent (the API destroy path) drops the cached location too."""
    agent_id, _host_id, agent = _full_snapshot_with_agent("doomed")
    agent_manager._handle_observe_event(make_full_agent_state_event([agent]))
    assert len(agent_manager.get_agent_matches_by_id(str(agent_id))) == 1

    agent_manager.remove_agent(str(agent_id))
    assert agent_manager.get_agent_matches_by_id(str(agent_id)) == []


def test_get_agent_info_by_id_resolves_from_state(agent_manager: AgentManager, tmp_path: Path) -> None:
    """get_agent_info_by_id builds an AgentInfo from the live state (with resolved dirs)."""
    with agent_manager._lock:
        agent_manager._agents["agent-1"] = AgentStateItem(
            id="agent-1", name="alpha", state="RUNNING", labels={"k": "v"}, work_dir="/w"
        )

    info = agent_manager.get_agent_info_by_id("agent-1")
    assert info is not None
    assert info.id == "agent-1"
    assert info.name == "alpha"
    assert info.labels == {"k": "v"}
    assert agent_manager.get_agent_info_by_id("missing") is None


def test_agent_state_event_locates_agent_immediately(agent_manager: AgentManager) -> None:
    """An AGENT_STATE event records the routing location (id/host/provider) at once,
    so the first message to a just-created agent skips discovery instead of waiting for
    the next full snapshot."""
    fresh = _agent_details("freshly-created")
    agent_manager._handle_observe_event(make_agent_state_event(fresh))

    matches = agent_manager.get_agent_matches_by_id(str(fresh.id))
    assert len(matches) == 1
    assert str(matches[0].agent_name) == "freshly-created"
    assert str(matches[0].host_id) == str(fresh.host.id)
    assert str(matches[0].provider_name) == "local"


def test_unknown_observe_event_type_is_ignored(agent_manager: AgentManager) -> None:
    """An observe line whose ``type`` is not one of the three agents-stream events is ignored.

    ``parse_observe_event_line`` returns None for unrecognized (forward-compatible)
    types, so the output-line handler must swallow it without raising or mutating
    the tracked agent set.
    """
    line = json.dumps(
        {
            "type": "AGENT_STATE_CHANGE",
            "timestamp": "2026-01-01T00:00:00.000000000Z",
            "event_id": "test-event-id",
            "source": "mngr/agent_states",
        }
    )
    agent_manager._handle_observe_line(line)
    assert agent_manager.get_agents() == []


def test_create_chat_raises_when_the_primary_work_dir_is_unknown(agent_manager: AgentManager) -> None:
    """A chat has nowhere to be created if the primary's work dir cannot be resolved.

    Both the registered agent and the own-work-dir fallback must be absent for the
    guard to bite, so clear the fallback the fixture provides.
    """
    with agent_manager._lock:
        agent_manager._agents.pop(agent_manager._own_agent_id, None)
        # Empty is the unset form: it is what the manager starts with when
        # MNGR_AGENT_WORK_DIR is absent, and the fallback treats it as falsy.
        agent_manager._own_work_dir = ""
    with pytest.raises(AgentCreationError, match="Cannot determine work directory"):
        agent_manager.create_chat("test")


def test_initial_discover_populates_agents(
    broadcaster: WebSocketBroadcaster,
) -> None:
    """Initial discovery populates agent list when discovery succeeds."""
    manager = AgentManager.build(broadcaster)
    manager._initial_discover()


def test_initial_discover_handles_errors(
    broadcaster: WebSocketBroadcaster,
) -> None:
    """Initial discovery handles errors gracefully when mngr is unavailable."""
    manager = AgentManager.build(broadcaster)
    manager._initial_discover()
    assert isinstance(manager.get_agents(), list)


def test_refresh_agents_does_not_crash(agent_manager: AgentManager, broadcaster: WebSocketBroadcaster) -> None:
    """Refresh agents handles errors gracefully and does not raise."""
    agent_manager._refresh_agents()
    assert isinstance(agent_manager.get_agents(), list)


def test_full_snapshot_replaces_agent_set(agent_manager: AgentManager, broadcaster: WebSocketBroadcaster) -> None:
    """A full state snapshot replaces the entire tracked agent set."""
    q = broadcaster.register()

    agent1 = _agent_details("agent-one", work_dir="/tmp/w1")
    agent2 = _agent_details("agent-two", work_dir="/tmp/w2")
    event = make_full_agent_state_event([agent1, agent2])

    agent_manager._handle_observe_event(event)

    agents = agent_manager.get_agents()
    assert len(agents) == 2

    raw = q.get_nowait()
    assert raw is not None
    msg = json.loads(raw)
    assert msg["type"] == "chats_updated"
    assert len(msg["chats"]) == 2


def _seed_creating_chat(agent_manager: AgentManager, chat_id: ChatId, name: str) -> None:
    with agent_manager._lock:
        agent_manager._provisional_chats[chat_id] = ProvisionalChat(
            chat_id=chat_id, name=name, account_id="acct-1", phase=ProvisionalChatPhase.CREATING
        )


def test_run_creation_registers_the_agent_and_settles_the_provisional_chat(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")
    q = broadcaster.register()

    agent_manager._run_creation(ChatId("test-id"), "test-id", "test-agent", ["true"], tmp_path, {}, HarnessType.CLAUDE)

    assert agent_manager.get_provisional_chat("test-id") is None
    agent = agent_manager.get_agent_by_id("test-id")
    assert agent is not None
    assert agent.name == "test-agent"
    messages = []
    while not q.empty():
        raw = q.get_nowait()
        assert raw is not None
        messages.append(json.loads(raw))
    completed = [message for message in messages if message["type"] == "provisional_chat_completed"]
    assert completed == [{"type": "provisional_chat_completed", "chat_id": "test-id", "success": True, "error": None}]


def test_a_created_chat_stays_listed_through_observe_events_that_predate_it(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """The observe stream reports a new agent seconds after its create returns; every event before
    that rebuilds the tracked agents without it, which must not unlist the chat the create landed."""
    created_id = str(MngrAgentId())
    _seed_creating_chat(agent_manager, ChatId(created_id), "Chat 1")
    agent_manager._run_creation(ChatId(created_id), created_id, "chat-1", ["true"], tmp_path, {}, HarnessType.CLAUDE)

    agent_manager._handle_observe_event(make_agent_state_event(_agent_details("older-chat")))
    agent_manager._handle_observe_event(make_full_agent_state_event([_agent_details("older-chat")]))

    assert created_id in {snapshot.chat_id for snapshot in agent_manager.get_chat_snapshots()}


def test_a_created_agent_the_observe_stream_never_reports_is_let_go(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """A create that never reaches the stream (the agent died before observe saw it) must not be held
    for good: the full snapshots are how the stream says what exists, so two of them without it end it."""
    created_id = str(MngrAgentId())
    (tmp_path / "agents" / created_id).mkdir(parents=True)
    _seed_creating_chat(agent_manager, ChatId(created_id), "Chat 1")
    agent_manager._run_creation(ChatId(created_id), created_id, "chat-1", ["true"], tmp_path, {}, HarnessType.CLAUDE)
    with agent_manager._lock:
        assert created_id in agent_manager._activity_tracked_agents
    # Model tracking follows ``_agents`` membership: the shared poller lists its paths
    # from it, so a held created agent is polled...
    assert created_id in agent_manager._list_model_state_paths()

    for _ in range(FULL_SNAPSHOTS_BEFORE_A_CREATED_AGENT_IS_LET_GO):
        agent_manager._handle_observe_event(make_full_agent_state_event([_agent_details("older-chat")]))

    assert agent_manager.get_agent_by_id(created_id) is None
    with agent_manager._lock:
        assert created_id not in agent_manager._activity_tracked_agents
    # ...and a let-go one is not.
    assert created_id not in agent_manager._list_model_state_paths()


def test_the_observe_stream_owns_a_created_agent_once_it_reports_it(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    created_id = MngrAgentId()
    _seed_creating_chat(agent_manager, ChatId(str(created_id)), "Chat 1")
    agent_manager._run_creation(
        ChatId(str(created_id)), str(created_id), "chat-1", ["true"], tmp_path, {}, HarnessType.CLAUDE
    )
    created = _agent_details("chat-1", agent_id=created_id)

    agent_manager._handle_observe_event(make_agent_state_event(created))
    agent_manager._handle_observe_event(make_agent_removed_event(created.id, created.name, created.host.id))

    assert agent_manager.get_agent_by_id(str(created_id)) is None


def test_a_send_to_a_chat_being_created_is_held_on_its_record_and_pushed_to_every_page(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """The record, not the page that sent it, keeps the message: a page closed meanwhile shows it on its return."""
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")
    q = broadcaster.register()

    assert agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-1", "first", HeldSendOrigin.CLIENT)
    assert agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-2", "second", HeldSendOrigin.CLIENT)
    # A retry of a send the chat app already took is not held twice.
    assert agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-1", "first", HeldSendOrigin.CLIENT)

    proto = agent_manager.get_provisional_chat("test-id")
    assert proto is not None
    assert [(held.message_id, held.text) for held in proto.held_sends] == [("m-1", "first"), ("m-2", "second")]
    pushed = _drain(q)
    assert [held["message_id"] for held in pushed[-1]["held_sends"]] == ["m-1", "m-2"]


def test_only_a_chat_being_created_holds_a_send(agent_manager: AgentManager) -> None:
    """A failed create takes no sends until it is tried again, and an unknown chat has nothing to hold them on."""
    seed_failed_chat(agent_manager, ChatId("failed-1"), "Chat 1")

    assert not agent_manager.hold_send_for_chat_being_created(ChatId("failed-1"), "m-1", "hi", HeldSendOrigin.CLIENT)
    assert not agent_manager.hold_send_for_chat_being_created(ChatId("unknown"), "m-1", "hi", HeldSendOrigin.CLIENT)


def test_run_creation_delivers_the_sends_held_while_it_ran_in_order_after_its_first_message(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")
    agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-1", "one", HeldSendOrigin.CLIENT)
    agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-2", "two", HeldSendOrigin.SCRIPT)
    delivered: list[tuple[str, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        delivered.append((text, message_id))
        return SendOutcome.OK

    agent_manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )

    agent_manager._run_creation(
        ChatId("test-id"),
        "test-id",
        "test-agent",
        ["true"],
        tmp_path,
        {},
        HarnessType.CLAUDE,
        first_message=FirstMessage(text="the first message", message_id="m-0"),
    )

    assert [text for text, _message_id in delivered] == ["the first message", "one", "two"]
    assert [message_id for _text, message_id in delivered[1:]] == ["m-1", "m-2"]
    # Once the agent is up a send finds it, so there is no create left to hold one for.
    assert not agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-3", "x", HeldSendOrigin.CLIENT)


def test_a_late_answer_kept_while_a_chat_is_created_is_dropped_as_the_other_held_sends_are(
    broadcaster: WebSocketBroadcaster, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every hand-over of a held send drops the answer to a request a previous recurrence of the chat left pending, so
    a send kept while the chat's agent is created is no exception. A send kept beside it is delivered."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    chat_id = ChatId("test-id")
    request_id = f"perm-{uuid4().hex}"
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(
            chats={
                _DIGEST_KEY: RecurringChatEntry(
                    chat_id=chat_id,
                    recurrence=1,
                    started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                    last_request=None,
                    in_flight=None,
                    abandoned_requests=(request_id,),
                )
            }
        )
    )
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats", recurring_chats_store=pointer_store)
    _seed_creating_chat(manager, chat_id, "Chat 1")
    manager.hold_send_for_chat_being_created(
        chat_id, "m-answer", _permission_answer(request_id), HeldSendOrigin.SCRIPT
    )
    manager.hold_send_for_chat_being_created(chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
    delivered: list[str] = []
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: delivered.append(message_id) or SendOutcome.OK,
        )
    )

    # Labels the chat was created under, so it lands as it is, with nothing to rename or move.
    labels = {"display_name": "Chat 1", "account": "acct-1"}

    manager._run_creation(chat_id, "test-id", "test-agent", ["true"], tmp_path, labels, HarnessType.CLAUDE)

    assert delivered == ["m-held"]
    assert pointer_store.read().chats[_DIGEST_KEY].abandoned_requests == ()


def test_set_launch_choice_puts_the_account_and_model_on_a_chat_still_being_created(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    other_account, _ = mint_account_dir()
    commit_account(other_account, "anthropic", "Anthropic")
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")
    q = broadcaster.register()
    pick = ModelPick(model_id="sonnet", effort=None, fast=False)

    agent_manager.set_launch_choice(ChatId("test-id"), other_account, pick)

    chosen = agent_manager.get_provisional_chat("test-id")
    assert chosen is not None
    assert (chosen.account_id, chosen.model_pick) == (other_account, pick)
    assert json.loads(q.get_nowait() or "")["type"] == "provisional_chat_created"
    with pytest.raises(AgentCreationError):
        agent_manager.set_launch_choice(ChatId("test-id"), "no-such-account", None)


class _RecordingSwitchAgentManager(AgentManager):
    """Records the switches it is asked to begin instead of running them."""

    switches: list[tuple[str, str, str, ModelPick | None]]

    def begin_switch(
        self,
        chat_id: ChatId,
        account_id: str,
        message: str,
        message_id: str,
        origin: HeldSendOrigin,
        model_pick: ModelPick | None = None,
        kind: ChatKind = ChatKind.AGENT,
        on_begun: Callable[[], None] | None = None,
    ) -> tuple[TransitionKind, HandoffPhase, str]:
        self.switches.append((str(chat_id), account_id, message, model_pick))
        return TransitionKind.HANDOFF, HandoffPhase.SUMMARIZING, ""


def test_a_chat_moved_to_another_account_while_it_was_created_switches_to_it_as_it_lands(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first message rides the switch, so the agent the chat lands on answers it; the create's own agent
    receives nothing."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    other_account, _ = mint_account_dir()
    commit_account(other_account, "anthropic", "Anthropic")
    manager = _RecordingSwitchAgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    manager.switches = []
    delivered: list[str] = []
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: delivered.append(text) or SendOutcome.OK,
        )
    )
    try:
        _seed_creating_chat(manager, ChatId("test-id"), "Chat 1")
        manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-1", "hello", HeldSendOrigin.CLIENT)
        pick = ModelPick(model_id="sonnet", effort=None, fast=False)
        manager.set_launch_choice(ChatId("test-id"), other_account, pick)

        manager._run_creation(
            ChatId("test-id"), "test-id", "chat-1", ["true"], tmp_path, {"account": "acct-1"}, HarnessType.CLAUDE
        )

        assert manager.switches == [("test-id", other_account, "hello", pick)]
        assert delivered == []
    finally:
        manager.stop()


def test_a_failed_create_keeps_its_held_sends(agent_manager: AgentManager, tmp_path: Path) -> None:
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")
    agent_manager.hold_send_for_chat_being_created(ChatId("test-id"), "m-1", "kept", HeldSendOrigin.CLIENT)

    agent_manager._run_creation(
        ChatId("test-id"), "test-id", "test-agent", ["sh", "-c", "exit 3"], tmp_path, {}, HarnessType.CLAUDE
    )

    failed = agent_manager.get_provisional_chat("test-id")
    assert failed is not None
    assert failed.phase is ProvisionalChatPhase.FAILED
    assert [held.text for held in failed.held_sends] == ["kept"]


def test_run_creation_tells_the_page_the_chat_landed_even_when_settling_it_fails(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The agent is up, so the create succeeded; a first message that could not be handed over is the
    settling step's problem and must not cost the waiting page its answer."""
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        raise OSError("the pane went away")

    agent_manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    q = broadcaster.register()

    with pytest.raises(OSError):
        agent_manager._run_creation(
            ChatId("test-id"),
            "test-id",
            "test-agent",
            ["true"],
            tmp_path,
            {},
            HarnessType.CLAUDE,
            first_message=FirstMessage(text="hello", message_id="m-hello"),
        )

    assert agent_manager.get_agent_by_id("test-id") is not None
    messages = []
    while not q.empty():
        raw = q.get_nowait()
        assert raw is not None
        messages.append(json.loads(raw))
    completed = [message for message in messages if message["type"] == "provisional_chat_completed"]
    assert completed == [{"type": "provisional_chat_completed", "chat_id": "test-id", "success": True, "error": None}]


def test_a_first_message_that_landed_is_told_of_under_its_own_id_and_a_refused_one_is_not(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The message a create leaves out is handed over under the id the sender's annotation carries, and what a
    landed message does next (a room's mentions) runs only for one that landed. A refused one is told to the pages
    instead, so the one that sent it can hand it back to its composer."""
    q = broadcaster.register()
    sent: list[tuple[str, str, str]] = []
    told: list[tuple[ChatId, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        sent.append((agent_info.id, text, message_id))
        return SendOutcome.OK if text != "refused" else SendOutcome.NOT_READY

    agent_manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    for chat_id, text in (("test-id", "@agent hello"), ("test-id-2", "refused")):
        _seed_creating_chat(agent_manager, ChatId(chat_id), f"Chat {chat_id}")
        agent_manager._run_creation(
            ChatId(chat_id),
            chat_id,
            f"agent-{chat_id}",
            ["true"],
            tmp_path,
            {},
            HarnessType.ROOM,
            first_message=FirstMessage(
                text=text,
                message_id=f"m-{chat_id}",
                on_delivered=lambda chat, message_id: told.append((chat, message_id)),
            ),
        )

    assert sent == [("test-id", "@agent hello", "m-test-id"), ("test-id-2", "refused", "m-test-id-2")]
    assert told == [(ChatId("test-id"), "m-test-id")]
    broadcasts: list[dict[str, Any]] = []
    while not q.empty():
        raw = q.get_nowait()
        assert raw is not None
        broadcasts.append(json.loads(raw))
    assert [message for message in broadcasts if message["type"] == "held_send_failed"] == [
        {
            "type": "held_send_failed",
            "chat_id": "test-id-2",
            "message_id": "m-test-id-2",
            "detail": UNDELIVERED_HELD_SEND_DETAIL,
            "kind": "not_ready",
        }
    ]


def test_run_creation_leaves_a_failed_chat_in_the_failed_phase_with_the_output_tail(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """A failed create is not forgotten: the page shows why, and can try again on the same account."""
    _seed_creating_chat(agent_manager, ChatId("test-id"), "Chat 1")
    cmd = ["sh", "-c", "echo first line; echo the real reason >&2; exit 3"]

    agent_manager._run_creation(ChatId("test-id"), "test-id", "test-agent", cmd, tmp_path, {}, HarnessType.CLAUDE)

    assert agent_manager.get_agent_by_id("test-id") is None
    proto = agent_manager.get_provisional_chat("test-id")
    assert proto is not None
    assert proto.phase is ProvisionalChatPhase.FAILED
    assert proto.account_id == "acct-1"
    assert proto.error is not None
    assert proto.error.startswith("mngr create exited with code 3")
    assert "the real reason" in proto.error


def test_handle_observe_line_empty_is_ignored(agent_manager: AgentManager) -> None:
    """Blank lines of the event file are silently ignored."""
    agent_manager._handle_observe_line("   ")
    assert agent_manager.get_agents() == []


def test_handle_observe_line_raises_on_invalid_json(agent_manager: AgentManager) -> None:
    """Invalid JSON in the event file surfaces as JSONDecodeError so the upstream bug is visible."""
    with pytest.raises(json.JSONDecodeError):
        agent_manager._handle_observe_line("not json {")
    assert agent_manager.get_agents() == []


def test_handle_observe_line_dispatches_agent_state(
    agent_manager: AgentManager,
) -> None:
    """Valid AGENT_STATE JSONL lines are parsed and dispatched."""
    test_agent_id = MngrAgentId()
    agent = _agent_details("obs-agent", agent_id=test_agent_id)
    event = make_agent_state_event(agent)
    line = json.dumps(event.model_dump(mode="json"))

    agent_manager._handle_observe_line(line)

    agents = agent_manager.get_agents()
    assert len(agents) == 1
    assert agents[0].id == str(test_agent_id)


def test_handle_observe_event_dispatches_full_state(
    agent_manager: AgentManager,
) -> None:
    """AGENTS_FULL_STATE events surface every agent they carry."""
    test_agent_id = MngrAgentId()
    agent = _agent_details("snap-agent", agent_id=test_agent_id)
    event = make_full_agent_state_event([agent])
    agent_manager._handle_observe_event(event)

    agents = agent_manager.get_agents()
    assert len(agents) == 1
    assert agents[0].id == str(test_agent_id)


def test_handle_observe_event_dispatches_agent_state(
    agent_manager: AgentManager,
) -> None:
    """AGENT_STATE events upsert the single agent they carry."""
    test_agent_id = MngrAgentId()
    agent = _agent_details("disc-agent", agent_id=test_agent_id)
    event = make_agent_state_event(agent)
    agent_manager._handle_observe_event(event)

    agents = agent_manager.get_agents()
    assert len(agents) == 1
    assert agents[0].id == str(test_agent_id)


def test_handle_observe_event_dispatches_agent_removed(
    agent_manager: AgentManager,
) -> None:
    """AGENT_REMOVED events drop the referenced agent."""
    test_agent_id = MngrAgentId()
    agent = _agent_details("to-destroy", agent_id=test_agent_id)
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    assert len(agent_manager.get_agents()) == 1

    agent_manager._handle_observe_event(make_agent_removed_event(agent.id, agent.name, agent.host.id))
    assert len(agent_manager.get_agents()) == 0


def test_full_snapshot_dropping_agents_removes_them(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """A later full snapshot that omits previously-tracked agents drops them and broadcasts.

    There is no host event on the observe stream, so the way a whole host's worth
    of agents disappears is a rebuild snapshot that no longer lists them.
    """
    agent_id_1 = MngrAgentId()
    agent_id_2 = MngrAgentId()

    agents = [_agent_details(f"agent-{str(aid)[:8]}", agent_id=aid) for aid in (agent_id_1, agent_id_2)]
    agent_manager._handle_observe_event(make_full_agent_state_event(agents))
    assert len(agent_manager.get_agents()) == 2

    # Register after seeding so the queue captures only the drop broadcast.
    q = broadcaster.register()
    agent_manager._handle_observe_event(make_full_agent_state_event([]))

    assert len(agent_manager.get_agents()) == 0
    assert agent_manager.get_agent_matches_by_id(str(agent_id_1)) == []
    assert agent_manager.get_agent_matches_by_id(str(agent_id_2)) == []
    raw = q.get_nowait()
    assert raw is not None
    msg = json.loads(raw)
    assert msg["type"] == "chats_updated"


def test_full_snapshot_omitting_agent_drops_it(
    agent_manager: AgentManager,
) -> None:
    """A rebuild snapshot that no longer lists a tracked agent drops it from the set."""
    agent_id = MngrAgentId()
    agent = _agent_details("host-agent", agent_id=agent_id)
    agent_manager._handle_observe_event(make_full_agent_state_event([agent]))
    assert len(agent_manager.get_agents()) == 1

    agent_manager._handle_observe_event(make_full_agent_state_event([]))
    assert len(agent_manager.get_agents()) == 0


# These confront each builder's argv with the live ``imbue.mngr.main.cli`` tree,
# so a subcommand/flag rename in a new mngr fails here at merge time rather than
# only surfacing at runtime. See ``mngr_cli_contract`` for the validator.


def _chat_create_argv(**overrides: Any) -> list[str]:
    """The argv for one demo chat on claude; ``overrides`` replace the builder's arguments."""
    arguments: dict[str, Any] = {
        "mngr_binary": "mngr",
        "name": "demo",
        "chat_id": ChatId("agent-123"),
        "agent_id": "agent-123",
        "primary_labels": {},
        "harness": HarnessType.CLAUDE,
    }
    return _build_chat_create_command(**{**arguments, **overrides})


def test_chat_create_argv_selects_harness_by_type_and_role_by_template() -> None:
    """The harness/role split is the contract: `--type` picks the harness, the lone
    `--template` picks the role.

    The harness rides `--type <harness>` (resolving `[agent_types.<harness>]`
    directly), and the `chat` role template -- which never sets `type` -- cannot
    clobber it.
    """
    argv = _chat_create_argv()
    assert argv[argv.index("--type") + 1] == HarnessType.CLAUDE
    templates = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"]
    assert templates == ["chat"]


def test_chat_create_argv_names_the_chat_in_the_agents_environment() -> None:
    """Every agent the app creates carries its chat's id as ``MINDS_CHAT_ID``, which is how a
    skill or script inside the workspace addresses the chat rather than the agent."""
    argv = _chat_create_argv()
    env_values = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--env"]
    assert "MINDS_CHAT_ID=agent-123" in env_values


def test_chat_create_argv_names_the_recurrence_in_a_label_and_the_environment_only_when_given_one() -> None:
    """An agent of a recurrence carries its id as a label and as a variable beside ``MINDS_CHAT_ID``, and the
    recurrence's number as a label, a room's agent included; a create given no recurrence carries none of them."""
    today = [
        "mngr",
        "create",
        "demo",
        "--id",
        "agent-123",
        "--transfer",
        "none",
        "--type",
        "claude",
        "--template",
        "chat",
        "--label",
        "user_created=true",
        "--label",
        "display_name=demo",
        "--env",
        "MINDS_CHAT_ID=agent-123",
        "--no-connect",
    ]
    assert _chat_create_argv() == today

    recurrence_id = recurrence_id_of_first_agent("agent-123")
    recurrence = RecurrenceMembership(recurrence_id=recurrence_id, recurrence_seq=3)
    carried = [
        "--label",
        f"{RECURRENCE_ID_LABEL_KEY}={recurrence_id}",
        "--label",
        f"{RECURRENCE_SEQ_LABEL_KEY}=3",
        "--env",
        f"{RECURRENCE_ID_ENV_VAR}={recurrence_id}",
    ]
    for harness in (HarnessType.CLAUDE, HarnessType.ROOM):
        argv = _chat_create_argv(harness=harness, recurrence=recurrence)
        assert_mngr_argv_valid(argv)
        at = argv.index("MINDS_CHAT_ID=agent-123") + 1
        assert argv[at : at + len(carried)] == carried
        assert argv[:at] + argv[at + len(carried) :] == _chat_create_argv(harness=harness)


def test_codex_chat_create_argv_accepted_by_live_cli() -> None:
    """The codex harness reuses the chat role verbatim; only the `--type` differs."""
    argv = _chat_create_argv(
        primary_labels={"project": "proj"},
        harness=HarnessType.CODEX,
    )
    assert_mngr_argv_valid(argv)
    assert argv[argv.index("--type") + 1] == HarnessType.CODEX
    templates = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"]
    assert templates == ["chat"]


def test_chat_create_argv_carries_a_seeded_first_message_only_when_given() -> None:
    """The seeded message rides the create as ``--message`` (delivered once the harness is ready);
    a plain chat's argv carries no ``--message`` at all."""
    seeded = _chat_create_argv(initial_message="/use-template https://github.com/example/a-template")
    assert_mngr_argv_valid(seeded)
    assert seeded[seeded.index("--message") + 1] == "/use-template https://github.com/example/a-template"

    plain = _chat_create_argv()
    assert "--message" not in plain


def test_chat_create_argv_accepted_by_live_cli() -> None:
    argv = _chat_create_argv(primary_labels={"workspace": "ws", "project": "proj"})
    assert_mngr_argv_valid(argv)
    # The chat carries user_created so the OOM launch wrapper puts it in the
    # dynamic chat band rather than the least-protected worker/unclassified band.
    assert "user_created=true" in argv


def test_every_harness_launches_through_the_oom_band_wrapper() -> None:
    """Each harness's ``[agent_types.<harness>]`` sends its launch through the OOM band
    wrapper, naming its own binary.

    A harness with no ``command`` runs unbanded: earlyoom then sheds it by raw kernel
    score instead of the user/worker tiering, so it can take a user's chat before a
    worker's build subprocess. That is not loud -- nothing fails, the agent just becomes
    disproportionately likely to be killed -- so it is pinned here rather than left to be
    noticed. Driven off ``HarnessType`` so a newly registered harness fails this until it
    is wired up, which is exactly how codex and pi went unbanded.
    """
    settings = tomllib.loads((Path(__file__).parents[5] / ".mngr" / "settings.toml").read_text())
    agent_types = settings["agent_types"]
    for harness in HarnessType:
        if harness is HarnessType.SEED:
            # The seed segment's pseudo-harness: no agent ever runs on it, so it has no agent
            # type and nothing to launch through the wrapper.
            continue
        command = agent_types[harness.value].get("command", "")
        assert "oom_priority/bin/agent_oom_launch.py" in command, f"{harness} launches unbanded"
        # The wrapper consumes argv[1] as the binary to exec, so it must actually be there.
        assert command.split()[-1], f"{harness} names the wrapper with no binary to exec"


def test_chat_create_argv_carries_no_launch_settings() -> None:
    """Plain chats launch at the harness defaults: no `-S` overrides at all. Fast
    mode rides the `fast` create template (see .mngr/settings.toml) or a switch
    once the agent is up, never the argv, so a chat launched without either
    starts at standard speed."""
    argv = _chat_create_argv()
    assert "-S" not in argv
    assert not any("fastMode" in token for token in argv)


def test_chat_create_argv_carries_a_callers_labels() -> None:
    """A create from outside the workspace (the Imbue Studio app's assist and update chats, through
    ``message_chat.py --create``) rides its labels on the same argv the app's own creates use."""
    argv = _chat_create_argv(extra_labels=["auto_open=true", "assist=true"])
    assert_mngr_argv_valid(argv)
    labels = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--label"]
    assert labels[-2:] == ["auto_open=true", "assist=true"]


def test_chat_create_argv_stacks_extra_role_templates_after_chat() -> None:
    """The launch template (`fast`) stacks via extra_role_templates; the resulting argv must
    resolve against the live CLI."""
    argv = _chat_create_argv(
        harness=HarnessType.CODEX,
        extra_role_templates=("fast",),
    )
    assert_mngr_argv_valid(argv)
    templates = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"]
    assert templates == ["chat", "fast"]


def test_chat_create_argv_builds_from_the_create_template_it_is_given_where_chat_stands_otherwise() -> None:
    """A routine's agent is built from ``automation`` (``.mngr/settings.toml``): it takes the place ``chat`` holds in
    every other chat's argv, with the launch templates still stacked after it, and the pinned mngr accepts it."""
    argv = _chat_create_argv(extra_role_templates=(FAST_ROLE_TEMPLATE,), create_template=CreateTemplate.AUTOMATION)
    assert_mngr_argv_valid(argv)
    templates = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"]
    assert templates == ["automation", "fast"]
    as_chat = [CreateTemplate.CHAT if tok == CreateTemplate.AUTOMATION else tok for tok in argv]
    assert as_chat == _chat_create_argv(extra_role_templates=(FAST_ROLE_TEMPLATE,))


def test_every_create_template_a_chat_can_be_built_from_is_one_the_workspace_defines() -> None:
    """mngr refuses a create naming a template its settings lack, and the argv validator cannot see that: so each
    value is pinned against ``.mngr/settings.toml`` here, where a rename of either fails at merge time."""
    settings = tomllib.loads((Path(__file__).parents[5] / ".mngr" / "settings.toml").read_text())
    for create_template in CreateTemplate:
        assert create_template.value in settings["create_templates"], f"no [create_templates.{create_template}]"


# A chat is an agent, so the project it was created inside rides the label mngr
# already propagates to the agent's children rather than a parallel list. The
# label is where a chat starts out filed, not an owner: membership is
# many-to-many and each view's member list says what that view shows.


def test_chat_project_label_prefers_the_project_the_chat_was_created_in() -> None:
    assert _chat_project_label({"project": "taxes"}, "website-redesign") == "website-redesign"


def test_chat_project_label_inherits_the_primary_agents_project_outside_any_project() -> None:
    assert _chat_project_label({"project": "taxes"}, "") == "taxes"


def test_chat_project_label_is_empty_when_nothing_names_a_project() -> None:
    """A chat filed in no project is fine -- Everything lists every object anyway."""
    assert _chat_project_label({}, "") == ""


def test_chat_create_argv_canonicalizes_the_name_and_labels_the_human_one() -> None:
    """A chat is created under its true name with the typed name as a label.

    Both are sent explicitly so the create works against any mngr,
    including one predating free-form names -- and the pair is what newer mngr
    derives for itself, so its "true name is the canonical form of the display
    name" rule holds either way.
    """
    argv = _chat_create_argv(name="Chat 2", chat_id=ChatId("agent-1"), agent_id="agent-1")

    assert argv[2] == "Chat-2"
    labels = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--label"]
    assert "display_name=Chat 2" in labels
    assert_mngr_argv_valid(argv)


def test_a_successor_create_argv_is_accepted_by_the_live_cli() -> None:
    """A handoff's create adds the chat membership labels after the account args, which mngr has
    to accept.

    That the successor's create carries no message -- the prompt follows through the send path once the
    model pick has landed -- is checked where the create is actually built, against the fake mngr's own
    argv log (``chat_handoffs_test.py``); asserting it here would only restate that this helper passes
    no message.
    """
    argv = _chat_create_argv(
        account_args=("--label", "account=acct-1"),
        extra_labels=("chat_id=agent-123", "chat_seq=2"),
    )
    assert_mngr_argv_valid(argv)
    labels = [argv[i + 1] for i, token in enumerate(argv) if token == "--label"]
    assert labels[-3:] == ["account=acct-1", "chat_id=agent-123", "chat_seq=2"]


def test_chat_rename_argv_accepted_by_live_cli() -> None:
    """A rename carries the same name pair a create does: canonical name + typed label.

    The canonical name is what an older mngr accepts, and the typed
    name rides the same atomic write as the rename so no observer sees the
    renamed agent without its ``display_name``.
    """
    argv = _build_chat_rename_command(mngr_binary="mngr", agent_id="agent-123", name="Planning notes")
    assert_mngr_argv_valid(argv)
    assert argv == ["mngr", "rename", "agent-123", "Planning-notes", "--label", "display_name=Planning notes"]


def test_chat_display_label_argv_accepted_by_live_cli() -> None:
    """A display-only rename rewrites the label without renaming anything."""
    argv = _build_chat_display_label_command(mngr_binary="mngr", agent_id="agent-123", name="Chat 2")
    assert_mngr_argv_valid(argv)
    assert argv == ["mngr", "label", "agent-123", "--label", "display_name=Chat 2"]


def _tracked_chat(manager: AgentManager, agent_id: str, name: str, display_name: str | None = None) -> None:
    labels = {} if display_name is None else {"display_name": display_name}
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id, name=name, state="RUNNING", labels=labels, work_dir=None
        )


def test_rename_chat_names_a_chat_still_being_created_at_once(
    broadcaster: WebSocketBroadcaster, false_binary: str
) -> None:
    """The stand-in binary always fails, so the rename returning quietly proves no mngr ran: the name goes on
    the provisional record, which every page hears, and the agent takes it as its create lands."""
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        _seed_creating_chat(manager, ChatId("proto-1"), "Chat 2")
        q = broadcaster.register()

        manager.rename_chat("proto-1", "Trip plans")

        renamed = manager.get_provisional_chat("proto-1")
        assert renamed is not None and renamed.name == "Trip plans"
        pushed = json.loads(q.get_nowait() or "")
        assert pushed["type"] == "provisional_chat_created" and pushed["name"] == "Trip plans"
    finally:
        manager.stop()


def test_rename_chat_refuses_a_chat_still_being_created_a_name_another_chat_has(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager = AgentManager.build(broadcaster)
    try:
        _seed_creating_chat(manager, ChatId("proto-1"), "Chat 2")
        _seed_creating_chat(manager, ChatId("proto-2"), "Trip plans")

        with pytest.raises(AgentNameConflictError):
            manager.rename_chat("proto-1", "trip plans")
    finally:
        manager.stop()


def test_a_chat_renamed_while_it_is_created_gives_its_agent_the_new_name_as_it_lands(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    go_path.touch()
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        _seed_creating_chat(manager, ChatId("test-id"), "Chat 1")
        manager.rename_chat("test-id", "Trip plans")

        manager._run_creation(
            ChatId("test-id"),
            "test-id",
            "chat-1",
            [mngr_binary, "create"],
            tmp_path,
            {"display_name": "Chat 1"},
            HarnessType.CLAUDE,
        )

        assert any(line.startswith("rename test-id") for line in argv_log.read_text().splitlines())
        agent = manager.get_agent_by_id("test-id")
        assert agent is not None
        assert agent.labels["display_name"] == "Trip plans"
    finally:
        manager.stop()


def test_rename_chat_leaves_mngr_alone_for_an_untracked_id(
    broadcaster: WebSocketBroadcaster,
    false_binary: str,
) -> None:
    """An id belonging to no agent has no mngr name to diverge from.

    The stand-in binary always exits non-zero, so this returning quietly is the
    proof that nothing was run: an actual invocation would have raised.
    """
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        manager.rename_chat("agent-nowhere", "Scratch")
    finally:
        manager.stop()


def test_rename_chat_raises_when_mngr_refuses(
    broadcaster: WebSocketBroadcaster,
    false_binary: str,
) -> None:
    """A non-zero ``mngr rename`` is an error, and the agent keeps its old name.

    The caller (the member-title endpoint) turns this into an error response and
    records nothing, so the two names cannot drift apart unnoticed.
    """
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2")
        with pytest.raises(AgentRenameError):
            manager.rename_chat("agent-7", "Planning notes")
        still_named = manager.get_agent_by_id("agent-7")
        assert still_named is not None
        assert still_named.name == "Chat-2"
    finally:
        manager.stop()


def test_rename_chat_rejects_a_name_already_held_by_another_chat(
    broadcaster: WebSocketBroadcaster,
    false_binary: str,
) -> None:
    """Names collide by canonical form, before mngr is even asked.

    "chat 3" canonicalizes to another agent's true name, so the rename is
    refused with the conflict error the endpoint answers 409 with -- and the
    always-failing stand-in binary proves the check fired first.
    """
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2", display_name="Chat 2")
        _tracked_chat(manager, "agent-8", "Chat-3", display_name="Chat 3")
        with pytest.raises(AgentNameConflictError):
            manager.rename_chat("agent-7", "chat 3")
    finally:
        manager.stop()


def test_rename_chat_refuses_the_primary_agent(
    broadcaster: WebSocketBroadcaster,
    false_binary: str,
) -> None:
    """The services agent's name belongs to the Imbue Studio app, not to a chat."""
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        with manager._lock:
            manager._agents["agent-1"] = AgentStateItem(
                id="agent-1", name="system-services", state="RUNNING", labels={"is_primary": "true"}, work_dir=None
            )
        with pytest.raises(AgentRenameError):
            manager.rename_chat("agent-1", "My machine")
    finally:
        manager.stop()


def test_rename_chat_rejects_a_name_with_no_usable_characters(
    broadcaster: WebSocketBroadcaster,
    false_binary: str,
) -> None:
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2")
        with pytest.raises(AgentRenameError):
            manager.rename_chat("agent-7", "!!!")
    finally:
        manager.stop()


def test_rename_placeholder_named_chat_renames_a_chat_still_called_chat_n(
    broadcaster: WebSocketBroadcaster,
    true_binary: str,
) -> None:
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2", display_name="Chat 2")

        is_renamed = manager.rename_placeholder_named_chat(ChatId("agent-7"), "Rome trip: plan five days")

        assert is_renamed
        renamed = manager.get_agent_by_id("agent-7")
        assert renamed is not None
        assert renamed.name == "Rome-trip-plan-five-days"
        assert renamed.labels["display_name"] == "Rome trip: plan five days"
    finally:
        manager.stop()


def test_rename_placeholder_named_chat_leaves_a_chosen_name_alone_without_running_mngr(
    broadcaster: WebSocketBroadcaster,
    false_binary: str,
) -> None:
    """The always-failing stand-in binary proves no rename was attempted: running it would have raised."""
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary)
    try:
        _tracked_chat(manager, "agent-7", "Planning-notes", display_name="Planning notes")

        assert not manager.rename_placeholder_named_chat(ChatId("agent-7"), "Rome trip: plan five days")
        assert not manager.rename_placeholder_named_chat(ChatId("agent-nowhere"), "Rome trip: plan five days")
    finally:
        manager.stop()


def test_a_seeded_chat_still_wearing_its_seed_title_is_renamed_like_a_minted_one(
    broadcaster: WebSocketBroadcaster,
    true_binary: str,
) -> None:
    """The Mind app seeds its "Welcome" chat; until someone names it, its seed title is a placeholder too."""
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary)
    try:
        chat_id = ChatId("agent-" + "5" * 32)
        agent_id = "agent-" + "6" * 32
        seed = make_chat_agent_entry(1, str(chat_id), is_archived=True, harness=HarnessType.SEED)
        record = ChatRecord(
            chat_id=chat_id, agents=(seed, make_chat_agent_entry(2, agent_id, is_archived=False)), seed_title="Welcome"
        )
        with manager._lock:
            manager._chat_record_by_id[chat_id] = record
        _tracked_chat(manager, agent_id, "Welcome", display_name="Welcome")
        assert manager.has_placeholder_name(chat_id)

        is_renamed = manager.rename_placeholder_named_chat(chat_id, "Sales report: summarize last quarter")

        assert is_renamed
        renamed = manager.get_agent_by_id(agent_id)
        assert renamed is not None
        assert renamed.labels["display_name"] == "Sales report: summarize last quarter"
        assert not manager.has_placeholder_name(chat_id)
    finally:
        manager.stop()


def test_a_seeded_chat_named_the_main_chat_keeps_its_name(broadcaster: WebSocketBroadcaster, true_binary: str) -> None:
    """The main chat's name is one the app chose, so its first message does not rename it."""
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary)
    try:
        chat_id = ChatId("agent-" + "7" * 32)
        agent_id = "agent-" + "8" * 32
        seed = make_chat_agent_entry(1, str(chat_id), is_archived=True, harness=HarnessType.SEED)
        record = ChatRecord(
            chat_id=chat_id,
            agents=(seed, make_chat_agent_entry(2, agent_id, is_archived=False)),
            seed_title=MAIN_CHAT_NAME,
        )
        with manager._lock:
            manager._chat_record_by_id[chat_id] = record
        _tracked_chat(manager, agent_id, "Main", display_name=MAIN_CHAT_NAME)

        assert not manager.has_placeholder_name(chat_id)
    finally:
        manager.stop()


def test_an_automatic_title_is_shown_over_a_chat_being_created_until_it_is_cleared(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    minted = agent_manager.mint_awaiting_chat("acct-1")
    q = broadcaster.register()

    agent_manager.show_automatic_title(minted.chat_id, "Rome trip: plan five days")

    broadcast = json.loads(q.get_nowait() or "")
    assert broadcast["type"] == "provisional_chat_created"
    assert broadcast["name"] == "Rome trip: plan five days"
    assert [shown.chat.name for shown in agent_manager.get_provisional_chats_as_shown()] == [
        "Rome trip: plan five days"
    ]
    # Shown, not given: the chat still wears its minted name, so the rename that follows may replace it
    assert agent_manager.has_placeholder_name(minted.chat_id)

    agent_manager.clear_automatic_title(minted.chat_id)

    assert [shown.chat.name for shown in agent_manager.get_provisional_chats_as_shown()] == [minted.name]


def test_renaming_a_chat_drops_the_automatic_title_shown_over_it(
    broadcaster: WebSocketBroadcaster,
    true_binary: str,
) -> None:
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2", display_name="Chat 2")
        manager.show_automatic_title(ChatId("agent-7"), "Rome trip: plan five days")
        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Rome trip: plan five days"]

        manager.rename_chat("agent-7", "Planning notes")

        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Planning notes"]
    finally:
        manager.stop()


def test_a_snapshot_read_before_a_rename_does_not_put_the_old_name_back(
    broadcaster: WebSocketBroadcaster,
    true_binary: str,
) -> None:
    """Seen in a real workspace: the observe stream delivered a snapshot it read before a rename after the rename
    returned, and the chat list showed the old name for seconds."""
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary)
    try:
        agent_id, host_id = MngrAgentId(), HostId()

        def observed(name: str, display_name: str) -> AgentDetails:
            return _agent_details(name, agent_id=agent_id, labels={"display_name": display_name}, host_id=host_id)

        manager._handle_observe_event(make_full_agent_state_event([observed("Chat-2", "Chat 2")]))
        manager.rename_chat(str(agent_id), "Planning notes")

        manager._handle_observe_event(make_full_agent_state_event([observed("Chat-2", "Chat 2")]))
        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Planning notes"]

        manager._handle_observe_event(make_full_agent_state_event([observed("Planning-notes", "Planning notes")]))
        # Once the stream has reported the rename, a name it reports later stands: someone renamed the chat since.
        manager._handle_observe_event(make_full_agent_state_event([observed("Chat-2", "Chat 2")]))
        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Chat 2"]
    finally:
        manager.stop()


def test_a_snapshot_read_between_two_quick_renames_does_not_put_either_old_name_back(
    broadcaster: WebSocketBroadcaster,
    true_binary: str,
) -> None:
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary)
    try:
        agent_id, host_id = MngrAgentId(), HostId()
        first = _agent_details("Chat-2", agent_id=agent_id, labels={"display_name": "Chat 2"}, host_id=host_id)
        manager._handle_observe_event(make_full_agent_state_event([first]))
        manager.rename_chat(str(agent_id), "Plans")
        manager.rename_chat(str(agent_id), "Trip plans")

        manager._handle_observe_event(make_full_agent_state_event([first]))

        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Trip plans"]
    finally:
        manager.stop()


def test_a_chosen_rename_typed_while_an_automatic_one_runs_lands_last(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
) -> None:
    """The automatic rename started first; the person's waits for it, so the chat ends up with the person's name."""
    mngr_binary, argv_log, gate = write_gated_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2", display_name="Chat 2")
        automatic = threading.Thread(
            target=manager.rename_placeholder_named_chat, args=(ChatId("agent-7"), "Rome trip: plan five days")
        )
        automatic.start()
        wait_until_true(lambda: argv_log.is_file(), 10, "the automatic rename's mngr call")
        chosen = threading.Thread(target=manager.rename_chat, args=("agent-7", "Planning notes"))
        chosen.start()

        gate.touch()
        automatic.join(timeout=10)
        chosen.join(timeout=10)

        automatic_call, chosen_call = argv_log.read_text().splitlines()
        assert "display_name=Rome trip: plan five days" in automatic_call
        assert "display_name=Planning notes" in chosen_call
        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Planning notes"]
    finally:
        manager.stop()


def test_while_a_chosen_rename_runs_no_automatic_name_is_shown_or_made(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
) -> None:
    mngr_binary, argv_log, gate = write_gated_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    try:
        _tracked_chat(manager, "agent-7", "Chat-2", display_name="Chat 2")
        chosen = threading.Thread(target=manager.rename_chat, args=("agent-7", "Planning notes"))
        chosen.start()
        wait_until_true(lambda: argv_log.is_file(), 10, "the chosen rename's mngr call")

        assert not manager.has_placeholder_name(ChatId("agent-7"))
        manager.show_automatic_title(ChatId("agent-7"), "Rome trip: plan five days")
        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Chat 2"]

        gate.touch()
        chosen.join(timeout=10)

        assert not manager.rename_placeholder_named_chat(ChatId("agent-7"), "Rome trip: plan five days")
        assert len(argv_log.read_text().splitlines()) == 1
        assert [snapshot.title for snapshot in manager.get_chat_snapshots()] == ["Planning notes"]
    finally:
        manager.stop()


def test_resolve_chat_account_binding_names_the_account_a_chat_is_created_on_and_the_one_it_runs_on(
    agent_manager: AgentManager,
) -> None:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    creating = agent_manager.mint_awaiting_chat(account_id)
    _tracked_chat(agent_manager, "agent-7", "Chat-2", display_name="Chat 2")
    with agent_manager._lock:
        tracked = agent_manager._agents["agent-7"]
        agent_manager._agents["agent-7"] = tracked.model_copy_update(
            to_update(tracked.field_ref().labels, {**tracked.labels, "account": account_id})
        )

    expected = ChatAccountBinding(harness=HarnessType.CLAUDE, account_dir=account_dir(account_id))
    assert agent_manager.resolve_chat_account_binding(creating.chat_id) == expected
    assert agent_manager.resolve_chat_account_binding(ChatId("agent-7")) == expected
    assert agent_manager.resolve_chat_account_binding(agent_manager.mint_awaiting_chat("").chat_id) is None
    assert agent_manager.resolve_chat_account_binding(ChatId("agent-nowhere")) is None

    delete_account(account_id)

    assert agent_manager.resolve_chat_account_binding(creating.chat_id) is None
    assert agent_manager.resolve_chat_account_binding(ChatId("agent-7")) is None


def _finished_rename(returncode: int, stderr: str, is_timed_out: bool = False) -> FinishedProcess:
    """A rename subprocess's result, as ``run_local_command_modern_version`` shapes it."""
    return FinishedProcess(
        returncode=returncode,
        stdout="",
        stderr=stderr,
        command=("mngr", "rename"),
        is_timed_out=is_timed_out,
        is_output_already_logged=False,
    )


def test_rename_failure_detail_names_our_own_timeout_rather_than_a_signal_number() -> None:
    """A timed-out rename is our cap, and has to read like one.

    ``run_local_command_modern_version`` SIGTERMs a run that hits its timeout
    and reports the kill as a negative return code, so the old wording turned
    the cap in ``_RENAME_TIMEOUT_SECONDS`` into "rename exited with code -15"
    -- which tells the user neither what went wrong nor whether the name landed.
    """
    detail = _rename_failure_detail(
        ["mngr", "rename", "agent-1", "Docs"], _finished_rename(-signal.SIGTERM, "", is_timed_out=True)
    )
    assert "did not finish within" in detail
    assert "-15" not in detail
    # It must not claim the rename did not happen: the subprocess was stopped
    # partway through work that spans the provider's data and a live tmux session.
    assert "may or may not have been applied" in detail


def test_rename_failure_detail_still_reads_as_a_timeout_when_the_kill_had_to_escalate() -> None:
    # A SIGTERM the process ignored escalates to SIGKILL, but the cause is
    # still the timeout -- which is why the wording keys off ``is_timed_out``
    # rather than off which signal did the stopping.
    detail = _rename_failure_detail(["mngr", "rename"], _finished_rename(-signal.SIGKILL, "", is_timed_out=True))
    assert "did not finish within" in detail


def test_rename_failure_detail_prefers_what_the_command_actually_said() -> None:
    detail = _rename_failure_detail(["mngr", "rename"], _finished_rename(1, "  name already taken  "))
    assert detail == "name already taken"


def test_rename_failure_detail_reports_an_ordinary_exit_code_as_one() -> None:
    detail = _rename_failure_detail(["mngr", "rename"], _finished_rename(2, ""))
    assert detail == "'rename' exited with code 2"


def test_rename_failure_detail_names_a_signal_we_did_not_send() -> None:
    # No ``is_timed_out``, so this SIGTERM was not our cap (the OOM shedder,
    # say) and must not be dressed up as one.
    assert _rename_failure_detail(["mngr", "rename"], _finished_rename(-signal.SIGTERM, "")) == (
        "'rename' was stopped by signal 15"
    )
    assert _rename_failure_detail(["mngr", "rename"], _finished_rename(-signal.SIGKILL, "")) == (
        "'rename' was stopped by signal 9"
    )


def test_create_chat_mints_the_first_free_numbered_name(
    agent_manager: AgentManager,
) -> None:
    """An empty requested name allocates "Chat N" server-side, filling gaps.

    "Chat 1" and "Chat 3" are held by live agents' display labels, so the mint
    lands on "Chat 2" -- and its canonical form is the agent's name.
    """
    _tracked_chat(agent_manager, "agent-1", "Chat-1", display_name="Chat 1")
    _tracked_chat(agent_manager, "agent-3", "Chat-3", display_name="Chat 3")
    created = agent_manager.create_chat("")
    agent_manager.stop()

    assert created.display_name == "Chat 2"
    assert created.name == "Chat-2"


def test_create_chat_counts_in_flight_creates_as_taken(
    agent_manager: AgentManager,
) -> None:
    """Two concurrent creates cannot both mint "Chat 1": an in-flight create's
    proto entry blocks the slot. The in-flight create is pinned as a proto
    entry directly, so the test cannot race its background completion."""
    with agent_manager._lock:
        agent_manager._provisional_chats[ChatId("proto-1")] = ProvisionalChat(
            chat_id=ChatId("proto-1"), name="Chat 1", phase=ProvisionalChatPhase.CREATING
        )
    created = agent_manager.create_chat("")
    agent_manager.stop()

    assert created.display_name == "Chat 2"


def test_create_chat_numbers_every_harness_under_the_one_chat_word(
    agent_manager: AgentManager,
    tmp_path: Path,
) -> None:
    """A codex chat is "Chat 2", not "Codex 1": one word for every harness and lane.

    A chat can move to another harness after it is named, so a name that said which
    harness it started on would be wrong the moment it moved; the provider row of the
    model bar is where the harness shows.
    """
    # The plain chat is created first, while there is nothing signed in, so it lands on
    # the workspace login as claude. Signing in afterwards is what makes the second one
    # codex -- the harness comes from the bound account, never from the name.
    chat = agent_manager.create_chat("")
    codex_account_id, _ = mint_account_dir()
    commit_account(codex_account_id, "openai", "OpenAI")
    codex = agent_manager.create_chat("", account_id=codex_account_id)
    agent_manager.stop()

    assert chat.display_name == "Chat 1"
    assert codex.display_name == "Chat 2"


def test_create_chat_rejects_an_explicit_name_that_collides(
    agent_manager: AgentManager,
) -> None:
    """An explicitly requested name that canonicalizes onto an existing agent's
    true name is refused up front (the endpoint answers 409), not left for the
    background mngr create to fail on."""
    _tracked_chat(agent_manager, "agent-1", "Chat-2", display_name="Chat 2")
    with pytest.raises(AgentNameConflictError):
        agent_manager.create_chat("chat 2")
    agent_manager.stop()


def test_create_chat_registers_the_pre_observe_state_under_the_name_pair(
    broadcaster: WebSocketBroadcaster,
    git_work_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    true_binary: str,
) -> None:
    """The AgentStateItem registered before observe relists carries the same
    canonical name + display_name label the created mngr agent will hold, so
    the UI renders identically before and after the relist.

    ``true`` stands in for a succeeding ``mngr create``; the agent's registration is the
    "creation thread finished" signal.
    """
    monkeypatch.setenv("MNGR_AGENT_ID", "test-agent-id")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(git_work_dir))
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager = AgentManager.build(broadcaster, mngr_binary=true_binary, chat_files_root=tmp_path / "chats")
    try:
        created = manager.create_chat("My planning chat")
        assert created.name == "My-planning-chat"

        wait_for(
            lambda: manager.get_agent_by_id(created.chat_id) is not None,
            timeout=30.0,
            error_message="the creation thread never registered the agent",
        )

        agent = manager.get_agent_by_id(created.chat_id)
        assert agent is not None
        assert agent.name == "My-planning-chat"
        assert agent.labels["display_name"] == "My planning chat"
        assert agent.labels["user_created"] == "true"
    finally:
        manager.stop()


def test_chat_create_argv_labels_the_project_the_chat_was_created_in() -> None:
    argv = _chat_create_argv(
        primary_labels={"workspace": "ws", "project": "taxes"},
        project_id="website-redesign",
    )
    assert "project=website-redesign" in argv
    assert "project=taxes" not in argv
    assert_mngr_argv_valid(argv)


def test_chat_create_argv_omits_the_project_label_when_there_is_no_project() -> None:
    argv = _chat_create_argv(primary_labels={"workspace": "ws"})
    assert not any(token.startswith("project=") for token in argv)
    assert_mngr_argv_valid(argv)


def test_serialized_agents_expose_the_project_label(broadcaster: WebSocketBroadcaster) -> None:
    """The workspace reads each chat's originating project off the agent payload."""
    manager = AgentManager.build(broadcaster)
    try:
        with manager._lock:
            for agent_id, labels in (
                ("filed", {"user_created": "true", "project": "taxes"}),
                ("unfiled", {"user_created": "true"}),
            ):
                manager._agents[agent_id] = AgentStateItem(
                    id=agent_id, name=agent_id, state="RUNNING", labels=labels, work_dir=None
                )
        project_by_id = {snapshot.chat_id: snapshot.project for snapshot in manager.get_chat_snapshots()}
        assert project_by_id == {"filed": "taxes", "unfiled": None}
    finally:
        manager.stop()


def test_serialized_agents_expose_the_display_name_label(broadcaster: WebSocketBroadcaster) -> None:
    """The human-readable name mngr holds rides along; ``name`` stays the true mngr name."""
    manager = AgentManager.build(broadcaster)
    try:
        with manager._lock:
            for agent_id, name, labels in (
                ("named", "Chat-1", {"user_created": "true", "display_name": "Chat 1"}),
                ("unnamed", "brave-otter", {"user_created": "true"}),
            ):
                manager._agents[agent_id] = AgentStateItem(
                    id=agent_id, name=name, state="RUNNING", labels=labels, work_dir=None
                )
        by_id = {snapshot.chat_id: snapshot for snapshot in manager.get_chat_snapshots()}
        assert by_id[ChatId("named")].title == "Chat 1"
        assert by_id[ChatId("unnamed")].title == "brave-otter"
        assert by_id[ChatId("named")].name == "Chat-1"
        assert by_id[ChatId("unnamed")].name == "brave-otter"
    finally:
        manager.stop()


def test_get_chat_ids_excludes_workers_and_primary(broadcaster: WebSocketBroadcaster) -> None:
    """Only chats are OOM-managed: workers and the primary keep their launch bands."""
    manager = AgentManager.build(broadcaster)
    try:
        with manager._lock:
            for agent_id, labels in (
                ("chat", {"user_created": "true"}),
                ("worker", {"agent_created": "true"}),
                ("primary", {"is_primary": "true"}),
            ):
                manager._agents[agent_id] = AgentStateItem(
                    id=agent_id, name=agent_id, state="RUNNING", labels=labels, work_dir=None
                )
        assert manager.get_chat_ids() == ["chat"]
    finally:
        manager.stop()


def _events_status_detail(manager: AgentManager) -> str:
    return manager.get_agent_events_status().detail


def _seed_sweep_candidates(manager: AgentManager) -> None:
    for agent_id, state, labels in (
        ("chat-running", "RUNNING", {"user_created": "true"}),
        ("chat-waiting", "WAITING", {"user_created": "true"}),
        ("chat-dead", "DEAD", {"user_created": "true"}),
        ("chat-stopped", "STOPPED", {"user_created": "true"}),
        ("worker-running", "RUNNING", {"agent_created": "true"}),
        ("primary-running", "RUNNING", {"is_primary": "true"}),
    ):
        seed_agent_state(manager, agent_id, name=f"{agent_id}-name", state=state, labels=labels)


def test_opted_in_chat_agents_exclude_dead_workers_primary_and_opted_out_chats(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A chat with no setting reads the default (on)."""
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    try:
        _seed_sweep_candidates(manager)
        assert manager.get_opted_in_running_chat_agent_names() == ["chat-running-name", "chat-waiting-name"]

        manager.set_autocompact_state(ChatId("chat-waiting"), ChatAutocompactState(is_enabled=False))

        assert manager.get_opted_in_running_chat_agent_names() == ["chat-running-name"]
    finally:
        manager.stop()


def test_the_sweep_names_the_providers_the_observe_stream_reported_its_agents_on(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The sweep hands mngr the providers its chats are on, so mngr skips resolving their names through the whole
    discovery event log; an agent the stream has not reported yet leaves mngr to resolve them itself. A name a
    stopped agent on another provider shares still names the live one's provider."""
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    try:
        local_chat = _agent_details("local-chat-41766", labels={"user_created": "true"})
        remote_chat = _agent_details(
            "remote-chat-41767", labels={"user_created": "true"}, provider_name=ProviderInstanceName("ssh")
        )
        live_namesake = _agent_details("shared-name-41769", labels={"user_created": "true"})
        stopped_namesake = _agent_details(
            "shared-name-41769",
            state=AgentLifecycleState.STOPPED,
            labels={"user_created": "true"},
            provider_name=ProviderInstanceName("ssh"),
        )
        manager._handle_observe_event(
            make_full_agent_state_event([local_chat, remote_chat, live_namesake, stopped_namesake])
        )
        seed_agent_state(manager, "unreported-41768", name="unreported-chat-41768", labels={"user_created": "true"})

        assert manager.get_provider_names_of_agents(["local-chat-41766"]) == ("local",)
        assert manager.get_provider_names_of_agents(["local-chat-41766", "remote-chat-41767"]) == ("local", "ssh")
        assert manager.get_provider_names_of_agents(["local-chat-41766", "unreported-chat-41768"]) is None
        assert manager.get_provider_names_of_agents(["shared-name-41769"]) == ("local", "ssh")
    finally:
        manager.stop()


def test_chats_on_a_harness_mngr_cannot_compact_are_never_swept(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    try:
        for agent_id, harness in (
            ("chat-claude", HarnessType.CLAUDE),
            ("chat-antigravity", HarnessType.ANTIGRAVITY),
            ("chat-opencode", HarnessType.OPENCODE),
        ):
            seed_agent_state(
                manager, agent_id, name=f"{agent_id}-name", labels={"user_created": "true"}, harness=harness
            )

        assert manager.get_opted_in_running_chat_agent_names() == ["chat-claude-name"]
    finally:
        manager.stop()


def test_with_the_default_off_only_chats_that_turned_idle_compaction_on_are_swept(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(autocompact_default=False))
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats", chat_settings=settings)
    try:
        _seed_sweep_candidates(manager)
        assert manager.get_opted_in_running_chat_agent_names() == []

        write_autocompact_state(tmp_path / "chats" / "chat-running", ChatAutocompactState(is_enabled=True))

        assert manager.get_opted_in_running_chat_agent_names() == ["chat-running-name"]
    finally:
        manager.stop()


def test_a_successors_agent_is_swept_by_its_chats_setting(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    """A successor's setting is its chat's (the folder is the chat's), not one of its own id."""
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    try:
        record = make_two_member_chat_record("agent-first", "agent-second")
        with manager._lock:
            manager._chat_record_by_id[record.chat_id] = record
        seed_agent_state(manager, "agent-second", name="Chat-1-next", labels={"user_created": "true"})
        write_autocompact_state(tmp_path / "chats" / record.chat_id, ChatAutocompactState(is_enabled=False))

        assert manager.get_opted_in_running_chat_agent_names() == []
    finally:
        manager.stop()


def test_the_harness_of_a_tracked_agent_is_found_by_its_name(broadcaster: WebSocketBroadcaster) -> None:
    manager = AgentManager.build(broadcaster)
    try:
        seed_agent_state(manager, "agent-named", name="Chat-named", labels={"user_created": "true"})

        assert manager.get_harness_of_agent_named("Chat-named") == "claude"
        assert manager.get_harness_of_agent_named("Chat-nobody") is None
    finally:
        manager.stop()


def test_toggling_idle_compaction_relabels_the_chats_agent_whether_running_or_stopped(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, loguru_records: list[str]
) -> None:
    """A label is a metadata write, so a stopped agent is relabeled too; the file is the setting either way."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    try:
        seed_agent_state(manager, "agent-alive", name="Chat-1", state="RUNNING")
        seed_agent_state(manager, "agent-stopped", name="Chat-2", state="STOPPED")

        manager.set_autocompact_state(ChatId("agent-alive"), ChatAutocompactState(is_enabled=False))
        manager.set_autocompact_state(ChatId("agent-stopped"), ChatAutocompactState(is_enabled=True))

        assert argv_log.read_text().splitlines() == [
            "label agent-alive --label autocompact=off",
            "label agent-stopped --label autocompact=on",
        ]
        assert manager.get_autocompact_state(ChatId("agent-alive")) == ChatAutocompactState(is_enabled=False)
        alive = manager.get_agent_by_id("agent-alive")
        assert alive is not None and alive.labels["autocompact"] == "off"
        toggle_logs = [record for record in loguru_records if "autocompact: toggle" in record]
        assert toggle_logs == [
            "INFO autocompact: toggle chat=agent-alive enabled=False",
            "INFO autocompact: toggle chat=agent-stopped enabled=True",
        ]
    finally:
        manager.stop()


def test_two_quick_toggles_leave_the_label_matching_the_last_setting_written(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A slow ``mngr label`` for the first toggle cannot finish after the second toggle's and overwrite it."""
    log_path = tmp_path / "mngr-argv.log"
    slow_mngr = tmp_path / "slow-fake-mngr"
    slow_mngr.write_text(
        "#!/bin/sh\n"
        f'printf "start %s\\n" "$*" >> "{log_path}"\n'
        'case "$*" in *autocompact=off*) sleep 0.5 ;; esac\n'
        f'printf "end %s\\n" "$*" >> "{log_path}"\n'
    )
    slow_mngr.chmod(0o755)
    manager = AgentManager.build(broadcaster, mngr_binary=str(slow_mngr), chat_files_root=tmp_path / "chats")
    chat_id = ChatId("agent-alive")
    try:
        seed_agent_state(manager, "agent-alive", name="Chat-1", state="RUNNING")
        turn_off = threading.Thread(
            target=manager.set_autocompact_state, args=(chat_id, ChatAutocompactState(is_enabled=False))
        )
        turn_on = threading.Thread(
            target=manager.set_autocompact_state, args=(chat_id, ChatAutocompactState(is_enabled=True))
        )
        turn_off.start()
        wait_until_true(
            lambda: log_path.exists() and "autocompact=off" in log_path.read_text(), 5, "the first relabel's start"
        )
        turn_on.start()
        turn_off.join(timeout=10)
        turn_on.join(timeout=10)

        file_state = read_autocompact_state(tmp_path / "chats" / chat_id)
        agent = manager.get_agent_by_id("agent-alive")
    finally:
        manager.stop()

    assert log_path.read_text().splitlines() == [
        "start label agent-alive --label autocompact=off",
        "end label agent-alive --label autocompact=off",
        "start label agent-alive --label autocompact=on",
        "end label agent-alive --label autocompact=on",
    ]
    assert file_state == ChatAutocompactState(is_enabled=True)
    assert agent is not None and agent.labels["autocompact"] == "on"


def test_toggling_a_chat_with_no_tracked_agent_writes_the_setting_and_runs_no_label(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A destroyed (untracked) agent has nothing to relabel; its next create stamps the label."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    try:
        manager.set_autocompact_state(ChatId("agent-destroyed"), ChatAutocompactState(is_enabled=False))

        assert not argv_log.exists()
        assert read_autocompact_state(tmp_path / "chats" / "agent-destroyed") == ChatAutocompactState(is_enabled=False)
    finally:
        manager.stop()


def test_a_failed_relabel_is_logged_and_keeps_the_setting(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, false_binary: str, loguru_records: list[str]
) -> None:
    manager = AgentManager.build(broadcaster, mngr_binary=false_binary, chat_files_root=tmp_path / "chats")
    try:
        seed_agent_state(manager, "agent-alive", name="Chat-1", state="RUNNING")

        manager.set_autocompact_state(ChatId("agent-alive"), ChatAutocompactState(is_enabled=False))

        assert manager.get_autocompact_state(ChatId("agent-alive")) == ChatAutocompactState(is_enabled=False)
        alive = manager.get_agent_by_id("agent-alive")
        assert alive is not None and "autocompact" not in alive.labels
        assert any(record.startswith("WARNING autocompact: could not relabel") for record in loguru_records)
    finally:
        manager.stop()


def test_agent_manager_autocompactor_custom_injection_and_lifecycle(
    broadcaster: WebSocketBroadcaster,
) -> None:
    custom_compactor = ChatAutoCompactor.build(list_opted_in_chat_agent_names=list, compact=lambda names: [])
    manager = AgentManager.build(broadcaster, autocompactor=custom_compactor)
    assert manager._autocompactor is custom_compactor
    assert manager._autocompactor._thread is None

    manager._autocompactor.start()
    assert manager._autocompactor._thread is not None
    assert manager._autocompactor._thread.is_alive()

    manager.stop()
    assert manager._autocompactor._thread is None


def test_manager_folds_the_events_the_observer_writes(agent_manager: AgentManager, tmp_path: Path) -> None:
    """The live agent view is the fold of the observer's event file, written by mngr's own writer.

    A full snapshot seeds the view, a state event upserts one agent, and a removal drops it;
    the stream reads healthy once the first snapshot has been folded.
    """
    get_observe_events_dir(tmp_path).mkdir(parents=True)
    with observer_holding_the_lock(tmp_path):
        agent_manager._start_follow()
        assert not agent_manager.get_agent_events_status().is_stream_healthy
        first = _agent_details("first-agent")
        append_observe_event(tmp_path, make_full_agent_state_event([first]))
        wait_for(lambda: [a.id for a in agent_manager.get_agents()] == [str(first.id)], timeout=10.0)
        assert agent_manager.is_agent_list_known()
        assert agent_manager.get_agent_events_status().is_stream_healthy

        second = _agent_details("second-agent")
        append_observe_event(tmp_path, make_agent_state_event(second))
        wait_for(lambda: len(agent_manager.get_agents()) == 2, timeout=10.0)

        append_observe_event(tmp_path, make_agent_removed_event(first.id, first.name, first.host.id))
        wait_for(lambda: [a.id for a in agent_manager.get_agents()] == [str(second.id)], timeout=10.0)


@pytest.mark.allow_warnings
def test_chat_booting_ahead_of_its_observer_reports_degraded_then_folds(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """supervisord starts the chat and the observer together in no guaranteed order.

    The chat must come up first without retrying: its health says no observer holds the
    lock, and the observer's opening snapshot seeds the view when it arrives.
    """
    get_observe_events_dir(tmp_path).mkdir(parents=True)
    agent_manager._start_follow()
    wait_for(lambda: "holds the lock" in _events_status_detail(agent_manager), timeout=10.0)
    assert not agent_manager.get_agent_events_status().is_stream_healthy
    assert not agent_manager.is_agent_list_known()

    with observer_holding_the_lock(tmp_path):
        agent = _agent_details("late-agent")
        append_observe_event(tmp_path, make_full_agent_state_event([agent]))
        wait_for(lambda: agent_manager.get_agent_events_status().is_stream_healthy, timeout=10.0)
        assert [a.id for a in agent_manager.get_agents()] == [str(agent.id)]


@pytest.mark.allow_warnings
def test_observer_dying_mid_run_keeps_the_last_list_and_reports_degraded(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """A shed or restarted observer no longer freezes the chat's agent view for good.

    The last known list stays served and the health says why it may be stale; the
    returning observer's opening snapshot replaces it and the health recovers.
    """
    get_observe_events_dir(tmp_path).mkdir(parents=True)
    before = _agent_details("before-restart")
    fd = acquire_observe_lock(tmp_path)
    agent_manager._start_follow()
    append_observe_event(tmp_path, make_full_agent_state_event([before]))
    wait_for(lambda: agent_manager.get_agent_events_status().is_stream_healthy, timeout=10.0)

    release_observe_lock(fd)
    # Releasing the lock changes nothing under the follower's directory watch, so the
    # outage is noticed on its next wake: a change in the events dir here, the fallback
    # poll (ten seconds) in production.
    (get_observe_events_dir(tmp_path) / "wake").touch()
    wait_for(lambda: "exited" in _events_status_detail(agent_manager), timeout=10.0)
    assert not agent_manager.get_agent_events_status().is_stream_healthy
    assert [a.id for a in agent_manager.get_agents()] == [str(before.id)]

    with observer_holding_the_lock(tmp_path):
        after = _agent_details("after-restart")
        append_observe_event(tmp_path, make_full_agent_state_event([after]))
        wait_for(lambda: agent_manager.get_agent_events_status().is_stream_healthy, timeout=15.0)
        wait_for(lambda: [a.id for a in agent_manager.get_agents()] == [str(after.id)], timeout=10.0)


def test_secondary_manager_never_writes_chat_memory_scores(broadcaster: WebSocketBroadcaster) -> None:
    """A second chat beside the live one gets a prioritizer with no writer, and the live one gets the real one."""
    secondary = AgentManager.build(broadcaster, is_secondary=True)
    live = AgentManager.build(broadcaster)
    try:
        assert secondary._oom_prioritizer._set_adj is None
        assert live._oom_prioritizer._set_adj is bands.set_oom_score_adj
    finally:
        secondary.stop()
        live.stop()


def test_ensure_activity_tracking_skips_when_state_dir_missing(agent_manager: AgentManager) -> None:
    """No activity tracking is started for an agent whose host_dir state directory is absent."""
    _seed_agent(agent_manager, "remote-agent")
    agent_manager._ensure_activity_tracking("remote-agent")
    try:
        with agent_manager._lock:
            assert "remote-agent" not in agent_manager._activity_tracked_agents
    finally:
        agent_manager.stop()


def test_ensure_activity_tracking_seeds_idle_state_silently(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """When the state dir exists, the agent is seeded as IDLE without broadcasting."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")

    listener = broadcaster.register()
    try:
        agent_manager._ensure_activity_tracking("agent-1")
        # No broadcast should have happened (lifecycle handlers broadcast separately).
        with pytest.raises(queue.Empty):
            listener.get_nowait()

        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.IDLE
            assert agent_manager._agents["agent-1"].activity_state == ActivityState.IDLE.value
    finally:
        agent_manager.stop()


def test_waiting_lifecycle_trusts_the_active_marker(agent_manager: AgentManager, tmp_path: Path) -> None:
    """The recompute's own wiring: the tracker-declared turn marker is statted and fed to
    derive, so a WAITING agent with a live `active` marker reads THINKING (the observe
    stream can miss a short turn; the marker flips promptly) and settles once it clears."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1", state="WAITING")
    agent_manager._ensure_activity_tracking("agent-1")
    agent_manager.update_session_events(
        "agent-1", [{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z", "content": "go"}]
    )
    assert agent_manager._activity_state_by_agent.get("agent-1") == ActivityState.IDLE

    (state_dir / "active").touch()
    agent_manager._recompute_activity_state("agent-1", broadcast_on_change=False)
    assert agent_manager._activity_state_by_agent.get("agent-1") == ActivityState.THINKING

    (state_dir / "active").unlink()
    agent_manager._recompute_activity_state("agent-1", broadcast_on_change=False)
    assert agent_manager._activity_state_by_agent.get("agent-1") == ActivityState.IDLE


def test_session_events_user_message_drives_thinking(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A user_message at the tail of the transcript flips activity_state to THINKING.

    Replaces the old behavior where THINKING was driven by a transient ``active``
    marker file -- that marker could leak past the end of a turn and falsely
    pin the indicator on "Thinking...". Transcript content is now authoritative.
    """
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    listener = broadcaster.register()
    try:
        agent_manager.update_session_events(
            "agent-1",
            [{"type": "user_message", "content": "go"}],
        )
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.THINKING
        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["activity_state"] == ActivityState.THINKING.value
    finally:
        agent_manager.stop()


def test_session_events_assistant_message_at_tail_is_idle(agent_manager: AgentManager, tmp_path: Path) -> None:
    """An assistant_message with no pending tools at the tail means IDLE."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    try:
        agent_manager.update_session_events(
            "agent-1",
            [
                {"type": "user_message", "content": "go"},
                {"type": "assistant_message", "tool_calls": []},
            ],
        )
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.IDLE
    finally:
        agent_manager.stop()


def test_update_session_events_flips_to_tool_running(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    listener = broadcaster.register()
    try:
        events_with_pending: list[dict[str, Any]] = [
            {
                "type": "assistant_message",
                "tool_calls": [{"tool_call_id": "call_a", "tool_name": "Bash"}],
            }
        ]
        agent_manager.update_session_events("agent-1", events_with_pending)

        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.TOOL_RUNNING

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["activity_state"] == ActivityState.TOOL_RUNNING.value

        # Once the result lands, we flip to THINKING (last event is tool_result,
        # no pending tool_use remains).
        events_resolved = events_with_pending + [{"type": "tool_result", "tool_call_id": "call_a"}]
        agent_manager.update_session_events("agent-1", events_resolved)
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.THINKING
    finally:
        agent_manager.stop()


def test_the_snapshot_names_the_running_call_of_the_agents_own_conversation(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A subagent's events never reach the activity tracker: its opening prompt does not end the call that delegated to
    it, and its own calls are not the agent's. The snapshot names the call the agent itself is running, and follows it
    when another starts while the state stays TOOL_RUNNING."""
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    agent_manager.register_main_session_filter("agent-1", lambda event: event.get("session_id") != "sub")
    # An agent missing from one listing stops and restarts its tracking, while its watcher registers the filter once.
    agent_manager._stop_activity_tracking("agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    def running_call_broadcast() -> dict[str, Any]:
        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        active_agent = latest["chats"][0]["active_agent"]
        assert active_agent["activity_state"] == ActivityState.TOOL_RUNNING.value
        return active_agent["running_tool_call"]

    def call(call_id: str, at: str, caption: str, session_id: str = "main") -> dict[str, Any]:
        return {
            "type": "assistant_message",
            "timestamp": at,
            "session_id": session_id,
            "tool_calls": [{"tool_call_id": call_id, "tool_name": "Bash", "caption_label": caption}],
        }

    listener = broadcaster.register()
    try:
        agent_manager.update_session_events(
            "agent-1",
            [
                {"type": "user_message", "timestamp": "2026-12-07T10:00:00Z", "session_id": "main", "content": "go"},
                call("c-agent", "2026-12-07T10:00:01Z", "Delegating to sub-agent…"),
                {"type": "user_message", "timestamp": "2026-12-07T10:00:02Z", "session_id": "sub", "content": "task"},
                call("c-sub", "2026-12-07T10:00:03Z", "Running sub work", session_id="sub"),
            ],
        )
        assert running_call_broadcast() == {"tool_call_id": "c-agent", "caption_label": "Delegating to sub-agent…"}

        agent_manager.update_session_events("agent-1", [call("c-tests", "2026-12-07T10:00:04Z", "Running npm test")])
        assert running_call_broadcast() == {"tool_call_id": "c-tests", "caption_label": "Running npm test"}

        agent_manager.update_session_events(
            "agent-1",
            [
                {"type": "tool_result", "timestamp": "2026-12-07T10:00:05Z", "session_id": "main", "tool_call_id": t}
                for t in ("c-agent", "c-tests")
            ],
        )
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.THINKING
            assert agent_manager._agents["agent-1"].running_tool_call is None
    finally:
        agent_manager.stop()


def test_update_session_events_no_op_when_not_tracked(agent_manager: AgentManager) -> None:
    """Calling update_session_events for an untracked agent is a quiet no-op.

    Beyond not raising, it must leave no residue in the per-agent caches:
    otherwise those entries would never be cleared (``_stop_activity_tracking``
    only fires for agents that were being tracked), accumulating indefinitely.
    """
    agent_manager.update_session_events(
        "ghost",
        [{"type": "assistant_message", "tool_calls": [{"tool_call_id": "x", "tool_name": "Bash"}]}],
    )
    with agent_manager._lock:
        assert "ghost" not in agent_manager._activity_state_by_agent
        assert "ghost" not in agent_manager._activity_tracker_by_agent


def test_reset_activity_state_clears_tool_running(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """reset_activity_state flips a stuck TOOL_RUNNING agent back to IDLE and broadcasts.

    Models the interrupt flow: the agent has an unmatched tool_use in its
    transcript (TOOL_RUNNING), then gets restarted. The restart leaves the
    transcript mid-turn, so without an explicit reset the indicator would
    stay pinned at TOOL_RUNNING.
    """
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    listener = broadcaster.register()
    try:
        agent_manager.update_session_events(
            "agent-1",
            [{"type": "assistant_message", "tool_calls": [{"tool_call_id": "call_a", "tool_name": "Bash"}]}],
        )
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.TOOL_RUNNING

        agent_manager.reset_activity_state("agent-1")

        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.IDLE
            assert agent_manager._agents["agent-1"].activity_state == ActivityState.IDLE.value

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["activity_state"] == ActivityState.IDLE.value
    finally:
        agent_manager.stop()


def test_reset_activity_state_no_op_when_not_tracked(agent_manager: AgentManager) -> None:
    """reset_activity_state for an untracked agent is a quiet no-op with no cache residue."""
    agent_manager.reset_activity_state("ghost")
    with agent_manager._lock:
        assert "ghost" not in agent_manager._activity_state_by_agent
        assert "ghost" not in agent_manager._activity_tracker_by_agent


def test_stale_transcript_tail_after_restart_shows_idle(agent_manager: AgentManager, tmp_path: Path) -> None:
    """A running agent whose mid-turn transcript predates the current Claude
    process is shown IDLE, not "Thinking...".

    Reproduces the container-restart case: the transcript still ends on a
    tool_result from the turn that was abandoned when the restart killed Claude,
    so the running-but-idle agent would otherwise stay pinned at THINKING. Once
    mngr touches ``claude_process_started`` on resume, its newer mtime marks the
    tail as stale and the indicator settles on IDLE.
    """
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    # The transcript ends on a tool_result from the distant past (the abandoned
    # turn): an assistant tool_use matched by its tool_result, nothing after.
    agent_manager.update_session_events(
        "agent-1",
        [
            {
                "type": "assistant_message",
                "tool_calls": [{"tool_call_id": "call_a", "tool_name": "Bash"}],
                "timestamp": "2020-01-01T00:00:00.000Z",
            },
            {"type": "tool_result", "tool_call_id": "call_a", "timestamp": "2020-01-01T00:00:01.000Z"},
        ],
    )

    # Before the restart marker exists, the mid-turn tail still reads as THINKING.
    with agent_manager._lock:
        assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.THINKING

    # mngr touches claude_process_started on resume; its mtime ("now") is well
    # after the 2020 transcript events.
    (state_dir / "claude_process_started").touch()

    # In production the post-restart observe snapshot drives this recompute.
    agent_manager._recompute_activity_state("agent-1", broadcast_on_change=False)

    with agent_manager._lock:
        assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.IDLE
        assert agent_manager._agents["agent-1"].activity_state == ActivityState.IDLE.value


def test_codex_agent_gets_a_transcript_turn_latch_tracker(agent_manager: AgentManager, tmp_path: Path) -> None:
    """codex builds a transcript-derived tracker like claude/pi, but its dot is a latch on the
    transcript's real-time turn markers -- NOT the (laggy/unreliable) mngr lifecycle. So a RUNNING
    lifecycle with no open turn in the transcript reads IDLE, not THINKING. Its ledger stays for the
    queue; the daemon-less connection attempt here is a graceful no-op."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX, state="RUNNING")
    agent_manager._ensure_activity_tracking("agent-1")
    with agent_manager._lock:
        assert "agent-1" in agent_manager._activity_tracked_agents
        assert isinstance(agent_manager._activity_tracker_by_agent.get("agent-1"), CodexActivityTracker)
    # RUNNING lifecycle but no turn marker observed -> IDLE (the dot follows the transcript, not mngr).
    assert agent_manager._activity_state_by_agent.get("agent-1") == ActivityState.IDLE
    # A real-time turn_started marker lights it to THINKING.
    agent_manager.update_session_events(
        "agent-1", [{"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_STARTED.value}]
    )
    assert agent_manager._activity_state_by_agent.get("agent-1") == ActivityState.THINKING
    # No daemon in the test, so the session has no live connection to tap through.
    assert agent_manager._session_by_agent["agent-1"].is_tap_available(has_queued=True) is False


def test_stop_activity_tracking_clears_caches(agent_manager: AgentManager, tmp_path: Path) -> None:
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    # Seed a non-default cached state so we can verify it's cleared.
    agent_manager.update_session_events(
        "agent-1",
        [{"type": "user_message", "content": "go"}],
    )

    with agent_manager._lock:
        assert "agent-1" in agent_manager._activity_tracked_agents
        assert "agent-1" in agent_manager._activity_state_by_agent
        assert "agent-1" in agent_manager._activity_tracker_by_agent

    agent_manager._stop_activity_tracking("agent-1")

    with agent_manager._lock:
        assert "agent-1" not in agent_manager._activity_tracked_agents
        assert "agent-1" not in agent_manager._activity_state_by_agent
        assert "agent-1" not in agent_manager._activity_tracker_by_agent


def _plain_queued_wire(snapshot: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The wire shape of queued entries whose content gets no render decision."""
    return [
        {**entry, "display": None, "display_label": None, "display_body": None, "author": None, "author_name": None}
        for entry in snapshot
    ]


_QUEUED_BACKGROUND_TASK_REPORT = (
    f"<{BACKGROUND_TASK_REPORT_TAG}>\n<summary>Wait for the worker (finished)</summary>\n"
    f"Exit code: 0\n</{BACKGROUND_TASK_REPORT_TAG}>"
)


def test_update_queued_messages_caches_broadcasts_and_serializes(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A fresh queued snapshot from the watcher is cached, broadcast, and serialized."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    listener = broadcaster.register()
    try:
        snapshot = [
            {"queued_id": "q1", "content": "hello", "timestamp": "2026-08-07T00:00:01.000Z", "is_sending": False}
        ]
        agent_manager.update_queued_messages("agent-1", snapshot)

        with agent_manager._lock:
            assert agent_manager._agents["agent-1"].queued_messages == (
                QueuedMessageState(queued_id="q1", content="hello", timestamp="2026-08-07T00:00:01.000Z"),
            )
        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["queued_messages"] == _plain_queued_wire(snapshot)
        assert [
            q.model_dump() for q in agent_manager.get_chat_snapshots()[0].active_agent.queued_messages
        ] == _plain_queued_wire(snapshot)
    finally:
        agent_manager.stop()


def test_a_queued_background_task_report_carries_its_notice_decision(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Waiting in the queue, a report already carries the decision its transcript turn will get,
    so the page can show its one-line notice rather than the raw report."""
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    listener = broadcaster.register()
    try:
        agent_manager.update_queued_messages(
            "agent-1",
            [{"queued_id": "q1", "content": _QUEUED_BACKGROUND_TASK_REPORT, "timestamp": "2026-08-07T00:00:01.000Z"}],
        )

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        [queued] = latest["chats"][0]["active_agent"]["queued_messages"]
        assert queued["content"] == _QUEUED_BACKGROUND_TASK_REPORT
        assert queued["display"] == DisplayKind.NOTICE.value
        assert queued["display_label"] == "Background task"
        assert queued["display_body"] == "Wait for the worker (finished)"
    finally:
        agent_manager.stop()


def test_a_queued_message_is_listed_under_its_sender_without_the_prefix(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The harness queues the text it was handed, a visitor's with the author prefix on it; the snapshot lists each
    queued message as its transcript turn will read: the sender joined from the chat's annotations (none for the
    owner's), and the words behind the prefix as the body."""
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    visitors_text = author_prefix("Bob") + "and one more thing"
    bob = ParticipantKey("user:user-bob-4471")
    agent_manager.set_author_annotations_reader(
        lambda chat_id: (new_author_annotation("m-1", bob, "Bob", visitors_text),) if chat_id == "agent-1" else ()
    )

    listener = broadcaster.register()
    try:
        agent_manager.update_queued_messages(
            "agent-1",
            [
                {"queued_id": "q1", "content": visitors_text, "timestamp": "2026-08-07T00:00:01.000Z"},
                {"queued_id": "q2", "content": "mine", "timestamp": "2026-08-07T00:00:02.000Z"},
            ],
        )

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        assert [
            {key: queued[key] for key in ("content", "author", "author_name", "display_body")}
            for queued in latest["chats"][0]["active_agent"]["queued_messages"]
        ] == [
            {
                "content": "[from: Bob] and one more thing",
                "author": "user:user-bob-4471",
                "author_name": "Bob",
                "display_body": "and one more thing",
            },
            {"content": "mine", "author": None, "author_name": None, "display_body": None},
        ]
    finally:
        agent_manager.stop()


def test_a_queued_report_keeps_its_notice_decision_through_an_idle_sweep_that_keeps_the_queue(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """agy's idle handler hands its queue back unchanged (it sends off-thread), so the swept
    snapshot must carry the same decision the arriving one did."""
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    snapshot = [
        {"queued_id": "q1", "content": _QUEUED_BACKGROUND_TASK_REPORT, "timestamp": "2026-08-07T00:00:01.000Z"}
    ]
    idle_calls: list[bool] = []

    def _keep_queue_handler() -> list[dict[str, Any]]:
        idle_calls.append(True)
        return snapshot

    agent_manager.register_queue_idle_handler("agent-1", _keep_queue_handler)
    listener = broadcaster.register()
    try:
        agent_manager.update_queued_messages("agent-1", snapshot)

        assert idle_calls == [True]
        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        [queued] = latest["chats"][0]["active_agent"]["queued_messages"]
        assert queued["display"] == DisplayKind.NOTICE.value
        assert queued["display_body"] == "Wait for the worker (finished)"
    finally:
        agent_manager.stop()


def test_shoulder_tap_available_reflects_queue_and_send_in_flight(agent_manager: AgentManager, tmp_path: Path) -> None:
    """The derived ``shoulder_tap_available`` is true iff something is queued AND no send is in
    flight (contract Shoulder-tap), recomputed at each serialize from the two authoritative
    pieces of manager state -- never stored, so it cannot go stale."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    def available() -> bool:
        return agent_manager.get_chat_snapshots()[0].active_agent.shoulder_tap_available

    # Empty queue -> unavailable (nothing to tap).
    assert available() is False

    # Something queued, no send in flight -> available.
    agent_manager.update_queued_messages("agent-1", [{"queued_id": "q1", "content": "hi", "timestamp": "t"}])
    assert available() is True

    # A send in flight greys it, even with a non-empty queue (the manager consults the
    # session's Sending state, which the session's own send maintains around delivery).
    session = agent_manager._session_by_agent["agent-1"]
    assert isinstance(session, FileHarnessSession)
    session._sending.record("t1", "mid-flight")
    assert available() is False

    # Send resolved -> available again.
    session._sending.resolve("t1")
    assert available() is True

    agent_manager.stop()


def test_update_queued_messages_no_op_when_not_tracked(agent_manager: AgentManager) -> None:
    """Pushing a queued snapshot for an untracked agent leaves no cache residue."""
    agent_manager.update_queued_messages("ghost", [{"queued_id": "q", "content": "x", "timestamp": "t"}])
    with agent_manager._lock:
        assert "ghost" not in agent_manager._queued_messages_by_agent


def test_working_to_idle_drains_the_queue_via_the_registered_handler(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """A working->IDLE transition invokes the watcher's queue backstop and clears the group."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    idle_calls: list[bool] = []

    def _drain_handler() -> list[dict[str, Any]]:
        idle_calls.append(True)
        return []

    agent_manager.register_queue_idle_handler("agent-1", _drain_handler)

    try:
        # A queued message is showing while the agent is thinking. The transcript goes
        # THINKING first: a snapshot arriving on an idle agent is swept at arrival by
        # ``update_queued_messages``'s pre-broadcast recompute, and in production the
        # enqueue only ever happens mid-turn.
        agent_manager.update_session_events("agent-1", [{"type": "user_message", "content": "go"}])
        agent_manager.update_queued_messages("agent-1", [{"queued_id": "q1", "content": "hi", "timestamp": "t"}])
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.THINKING
            assert len(agent_manager._agents["agent-1"].queued_messages) == 1

        # The turn ends (assistant reply, no pending tools) -> IDLE, so the backstop fires.
        agent_manager.update_session_events(
            "agent-1",
            [{"type": "user_message", "content": "go"}, {"type": "assistant_message", "tool_calls": []}],
        )
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.IDLE
            assert agent_manager._agents["agent-1"].queued_messages == ()
        assert idle_calls == [True]
    finally:
        agent_manager.stop()


def test_idle_to_working_folds_the_busy_handlers_snapshot(agent_manager: AgentManager, tmp_path: Path) -> None:
    """An IDLE->working transition with something queued invokes the watcher's busy handler, so
    what an idle reading marked as being sent goes back to plain queued for the turn."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    sending = [{"queued_id": "q2", "content": "second", "timestamp": "t", "is_sending": True}]
    busy_calls: list[bool] = []

    def _busy_handler() -> list[dict[str, Any]] | None:
        busy_calls.append(True)
        return [{**sending[0], "is_sending": False}]

    agent_manager.register_queue_idle_handler("agent-1", lambda: sending)
    agent_manager.register_queue_busy_handler("agent-1", _busy_handler)
    try:
        # The snapshot a dequeue pushes arrives while the agent still reads IDLE: the idle
        # backstop marks what is left.
        agent_manager.update_queued_messages("agent-1", [{**sending[0], "is_sending": False}])
        with agent_manager._lock:
            assert [message.is_sending for message in agent_manager._agents["agent-1"].queued_messages] == [True]
        assert busy_calls == []

        # The dequeued prompt is folded in: the agent reads THINKING and the mark is undone.
        agent_manager.update_session_events("agent-1", [{"type": "user_message", "content": "first"}])
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.THINKING
            assert [message.is_sending for message in agent_manager._agents["agent-1"].queued_messages] == [False]
        assert busy_calls == [True]
    finally:
        agent_manager.stop()


def test_idle_agent_with_a_stale_queue_is_swept_without_a_transition(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """The backstop is level-triggered: an already-IDLE agent that shows a queued
    survivor is swept on the next recompute, even with no working->IDLE edge.

    The survivor is seeded straight into the caches -- the shape of residue that
    reached the manager with no trigger having run (a snapshot arriving through
    ``update_queued_messages`` is already swept at arrival by its own pre-broadcast
    recompute, covered separately)."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    # _ensure_activity_tracking seeds IDLE with no working->IDLE transition.
    agent_manager._ensure_activity_tracking("agent-1")

    idle_calls: list[bool] = []

    def _drain_handler() -> list[dict[str, Any]]:
        idle_calls.append(True)
        return []

    agent_manager.register_queue_idle_handler("agent-1", _drain_handler)
    try:
        with agent_manager._lock:
            assert agent_manager._activity_state_by_agent["agent-1"] == ActivityState.IDLE
            # A stale queued entry is showing on the idle agent (no turn in flight).
            stale = (QueuedMessageState(queued_id="q1", content="stale", timestamp="t"),)
            agent_manager._queued_messages_by_agent["agent-1"] = stale
            agent_state = agent_manager._agents["agent-1"]
            agent_manager._agents["agent-1"] = agent_state.model_copy_update(
                to_update(agent_state.field_ref().queued_messages, stale)
            )

        # A plain recompute (agent still IDLE, no edge) must sweep it.
        agent_manager._recompute_activity_state("agent-1", broadcast_on_change=False)
        with agent_manager._lock:
            assert agent_manager._agents["agent-1"].queued_messages == ()
        assert idle_calls == [True]
    finally:
        agent_manager.stop()


def test_queued_snapshot_arriving_while_idle_is_swept_before_broadcast(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A non-empty queued snapshot arriving while the derived state is IDLE (e.g.
    the priming replay resurrecting a dead process's dangling enqueues for a
    stopped agent) triggers the sweep at arrival, and the broadcast carries the
    drained snapshot -- the phantoms are never rendered."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    idle_calls: list[bool] = []

    def _drain_handler() -> list[dict[str, Any]]:
        idle_calls.append(True)
        return []

    agent_manager.register_queue_idle_handler("agent-1", _drain_handler)
    listener = broadcaster.register()
    try:
        agent_manager.update_queued_messages("agent-1", [{"queued_id": "q1", "content": "ghost", "timestamp": "t"}])

        with agent_manager._lock:
            assert agent_manager._agents["agent-1"].queued_messages == ()
        assert idle_calls == [True]
        # The arrival still broadcasts, and no broadcast ever carried the phantom.
        updates = [m for m in _drain(listener) if m.get("type") == "chats_updated"]
        assert updates
        for update in updates:
            assert update["chats"][0]["active_agent"]["queued_messages"] == []
    finally:
        agent_manager.stop()


def test_stopped_codex_agent_snapshot_is_swept_before_any_broadcast(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A codex agent whose daemon generation died drops any cached queue chips before broadcast.

    codex's queue is EPHEMERAL and lives with its live ledger; an abrupt daemon kill emits no idle
    sweep, so the dead-lifecycle recompute is what clears the cached chips and settles the dot to
    IDLE. No broadcast ever contains the phantoms.
    """
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX, state="STOPPED")
    agent_manager._ensure_activity_tracking("agent-1")

    try:
        listener = broadcaster.register()
        # The dead generation's orphan chips arrive from a late snapshot push.
        agent_manager.update_queued_messages("agent-1", [{"queued_id": "q1", "content": "phantom", "timestamp": "t"}])

        messages = _drain(listener)
        updates = [message for message in messages if message.get("type") == "chats_updated"]
        assert updates, "the snapshot arrival still broadcasts (the swept state)"
        for update in updates:
            assert update["chats"][0]["active_agent"]["queued_messages"] == []
        assert updates[-1]["chats"][0]["active_agent"]["activity_state"] == ActivityState.IDLE.value
        with agent_manager._lock:
            assert agent_manager._agents["agent-1"].queued_messages == ()
    finally:
        agent_manager.stop()


def test_queued_snapshot_arriving_mid_turn_is_kept(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The same snapshot arriving with seeded mid-turn signals (derive non-IDLE)
    is kept: the pre-broadcast sweep only drains an idle agent's queue, so a live
    agent's genuine mirror survives a backend-restart replay."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")

    idle_calls: list[bool] = []

    def _drain_handler() -> list[dict[str, Any]]:
        idle_calls.append(True)
        return []

    agent_manager.register_queue_idle_handler("agent-1", _drain_handler)
    # Seeded mid-turn signals: a user_message at the tail derives THINKING.
    agent_manager.update_session_events("agent-1", [{"type": "user_message", "content": "go"}])
    listener = broadcaster.register()
    try:
        snapshot = [{"queued_id": "q1", "content": "parked", "timestamp": "t", "is_sending": False}]
        agent_manager.update_queued_messages("agent-1", snapshot)

        with agent_manager._lock:
            assert agent_manager._agents["agent-1"].queued_messages == (
                QueuedMessageState(queued_id="q1", content="parked", timestamp="t"),
            )
        assert idle_calls == []
        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["queued_messages"] == _plain_queued_wire(snapshot)
    finally:
        agent_manager.stop()


def test_unknown_lifecycle_codex_keeps_its_queued_snapshot(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """UNKNOWN is non-evidence (an unreachable provider, not a death): a codex agent's queued snapshot
    survives it -- the queue clear only fires on a positively-dead state. The dot, now lifecycle-driven
    like claude, cannot confirm a live turn under UNKNOWN (codex has no ``active`` marker), so it reads
    IDLE, while the queue is left untouched."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX, state="UNKNOWN")
    agent_manager._ensure_activity_tracking("agent-1")

    try:
        listener = broadcaster.register()
        snapshot = [{"queued_id": "q1", "content": "still parked", "timestamp": "t", "is_sending": False}]
        agent_manager.update_queued_messages("agent-1", snapshot)

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        assert latest["chats"][0]["active_agent"]["queued_messages"] == _plain_queued_wire(snapshot)
        assert latest["chats"][0]["active_agent"]["activity_state"] == ActivityState.IDLE.value
        with agent_manager._lock:
            assert len(agent_manager._agents["agent-1"].queued_messages) == 1
    finally:
        agent_manager.stop()


def test_running_mid_turn_codex_snapshot_passes_through_unchanged(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A codex agent mid-turn (an open turn in the transcript -> THINKING) keeps its queued snapshot:
    a non-dead agent that is working never triggers the idle stale-queue sweep, so the broadcast
    carries the chips."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX, state="RUNNING")
    agent_manager._ensure_activity_tracking("agent-1")

    try:
        # Mid-turn = the transcript's latest marker is turn_started -> the dot latches to THINKING.
        agent_manager.update_session_events(
            "agent-1", [{"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_STARTED.value}]
        )
        listener = broadcaster.register()
        snapshot = [{"queued_id": "q1", "content": "queued mid-turn", "timestamp": "t", "is_sending": False}]
        agent_manager.update_queued_messages("agent-1", snapshot)

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        assert latest["chats"][0]["active_agent"]["queued_messages"] == _plain_queued_wire(snapshot)
        assert latest["chats"][0]["active_agent"]["activity_state"] == ActivityState.THINKING.value
        with agent_manager._lock:
            assert len(agent_manager._agents["agent-1"].queued_messages) == 1
    finally:
        agent_manager.stop()


def test_stop_activity_tracking_clears_queued_caches(agent_manager: AgentManager, tmp_path: Path) -> None:
    """Stopping tracking drops the queued snapshot and both queue handlers alongside activity state."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    agent_manager.register_queue_idle_handler("agent-1", lambda: [])
    agent_manager.register_queue_busy_handler("agent-1", lambda: None)
    agent_manager.update_queued_messages("agent-1", [{"queued_id": "q1", "content": "hi", "timestamp": "t"}])

    with agent_manager._lock:
        assert "agent-1" in agent_manager._queued_messages_by_agent
        assert "agent-1" in agent_manager._queue_idle_handler_by_agent
        assert "agent-1" in agent_manager._queue_busy_handler_by_agent

    agent_manager._stop_activity_tracking("agent-1")

    with agent_manager._lock:
        assert "agent-1" not in agent_manager._queued_messages_by_agent
        assert "agent-1" not in agent_manager._queue_idle_handler_by_agent
        assert "agent-1" not in agent_manager._queue_busy_handler_by_agent


def test_provider_snapshot_preserves_queued_messages_for_tracked_agent(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A re-listing observe snapshot must not wipe an already-tracked agent's queued group."""
    test_agent_id = MngrAgentId()
    str_id = str(test_agent_id)

    state_dir = tmp_path / "agents" / str_id
    state_dir.mkdir(parents=True)

    agent = _agent_details("snapshot-agent", agent_id=test_agent_id, work_dir=str(tmp_path / "work"))
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    agent_manager.update_queued_messages(str_id, [{"queued_id": "q1", "content": "hi", "timestamp": "t"}])

    listener = broadcaster.register()
    try:
        agent_manager._handle_observe_event(make_full_agent_state_event([agent]))
        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["agent_id"] == str_id
        assert agents[0]["queued_messages"] == _plain_queued_wire(
            [{"queued_id": "q1", "content": "hi", "timestamp": "t", "is_sending": False}]
        )
    finally:
        agent_manager.stop()


def test_agent_removed_event_fires_removal_side_effects(agent_manager: AgentManager, tmp_path: Path) -> None:
    """An AGENT_REMOVED event drops the agent and clears its activity tracking and caches."""
    test_agent_id = MngrAgentId()
    str_id = str(test_agent_id)

    state_dir = tmp_path / "agents" / str_id
    state_dir.mkdir(parents=True)
    agent = _agent_details("to-destroy", agent_id=test_agent_id)
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    with agent_manager._lock:
        assert str_id in agent_manager._activity_tracked_agents

    agent_manager._handle_observe_event(make_agent_removed_event(agent.id, agent.name, agent.host.id))

    assert agent_manager.get_agent_by_id(str_id) is None
    with agent_manager._lock:
        assert str_id not in agent_manager._activity_tracked_agents
        assert str_id not in agent_manager._activity_state_by_agent


def test_agent_removed_event_drops_pending_permissions_and_presence(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """The observe path forgets the same per-agent state ``remove_agent`` does: a chat destroyed
    from the CLI must not keep a pending permission request or an open presence report."""
    test_agent_id = MngrAgentId()
    str_id = str(test_agent_id)
    (tmp_path / "agents" / str_id).mkdir(parents=True)
    agent = _agent_details("to-destroy", agent_id=test_agent_id)
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    with agent_manager._lock:
        agent_manager._pending_permission_ids_by_agent[str_id] = {"evt-1"}
    agent_manager.record_presence(ChatId(str_id), _visible_report())
    assert agent_manager.has_pending_permission(ChatId(str_id))
    assert agent_manager._oom_prioritizer._presence.is_open(ChatId(str_id))

    agent_manager._handle_observe_event(make_agent_removed_event(agent.id, agent.name, agent.host.id))

    assert not agent_manager.has_pending_permission(ChatId(str_id))
    assert not agent_manager._oom_prioritizer._presence.is_open(ChatId(str_id))


def test_provider_snapshot_preserves_activity_state_for_tracked_agent(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A per-provider snapshot must not wipe the activity_state of agents that
    are already being tracked for activity.

    Regression test: ``_handle_observe_event`` rebuilds ``_agents`` wholesale
    from the raw observe payload (which has no ``activity_state`` field) on every
    event. Only ids in the membership delta's ``added`` set get an
    ``_ensure_activity_tracking`` recompute, so a snapshot that merely re-lists an
    already-known agent reports it in neither add nor remove. Without re-applying
    the cached state, the broadcast that follows would emit ``activity_state=None``
    for every previously-tracked agent and the chat panel indicator would briefly
    disappear.
    """
    test_agent_id = MngrAgentId()
    str_id = str(test_agent_id)

    state_dir = tmp_path / "agents" / str_id
    state_dir.mkdir(parents=True)

    # First, simulate the agent already being tracked with a live watcher
    # whose transcript signals TOOL_RUNNING (a call with no result yet).
    agent = _agent_details("snapshot-agent", agent_id=test_agent_id, work_dir=str(tmp_path / "work"))
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    agent_manager.update_session_events(
        str_id,
        [
            {"type": "user_message", "timestamp": "2026-12-07T10:00:00Z", "content": "go"},
            {
                "type": "assistant_message",
                "timestamp": "2026-12-07T10:00:01Z",
                "tool_calls": [{"tool_call_id": "c1", "tool_name": "Bash", "caption_label": "Running npm test"}],
            },
        ],
    )
    running_call = {"tool_call_id": "c1", "caption_label": "Running npm test"}
    with agent_manager._lock:
        assert agent_manager._activity_state_by_agent[str_id] == ActivityState.TOOL_RUNNING
        assert agent_manager._agents[str_id].activity_state == ActivityState.TOOL_RUNNING.value

    # Now drain prior broadcasts so the snapshot's broadcast is the only one
    # we read.
    listener = broadcaster.register()
    try:
        snapshot_event = make_full_agent_state_event([agent])
        agent_manager._handle_observe_event(snapshot_event)

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        # The broadcast must carry the cached activity_state and running call, not None.
        assert agents[0]["agent_id"] == str_id
        assert agents[0]["activity_state"] == ActivityState.TOOL_RUNNING.value
        assert agents[0]["running_tool_call"] == running_call

        with agent_manager._lock:
            assert agent_manager._agents[str_id].activity_state == ActivityState.TOOL_RUNNING.value
    finally:
        agent_manager.stop()


def test_agent_state_event_stopped_flips_lifecycle_and_activity_to_idle(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A STOPPED AGENT_STATE event for a tracked, thinking agent broadcasts state=STOPPED
    and re-gates its activity indicator to IDLE.

    The observe stream now carries each agent's real lifecycle state, so an agent
    whose process dies on its own arrives as STOPPED. Because STOPPED is not in
    ``RUNNING_LIFECYCLE_STATES``, the recompute pass must settle its activity to
    IDLE even though the transcript tail still reads THINKING.
    """
    test_agent_id = MngrAgentId()
    str_id = str(test_agent_id)

    state_dir = tmp_path / "agents" / str_id
    state_dir.mkdir(parents=True)

    running = _agent_details("dying-agent", agent_id=test_agent_id, state=AgentLifecycleState.RUNNING)
    agent_manager._handle_observe_event(make_agent_state_event(running))
    # A pending user_message with no reply pins the transcript-derived state at THINKING.
    agent_manager.update_session_events(str_id, [{"type": "user_message", "content": "go"}])
    with agent_manager._lock:
        assert agent_manager._activity_state_by_agent[str_id] == ActivityState.THINKING

    listener = broadcaster.register()
    try:
        stopped = _agent_details("dying-agent", agent_id=test_agent_id, state=AgentLifecycleState.STOPPED)
        agent_manager._handle_observe_event(make_agent_state_event(stopped))

        latest = _last_chats_updated(_drain(listener))
        assert latest is not None
        agents = [chat["active_agent"] for chat in latest["chats"]]
        assert isinstance(agents, list)
        assert agents[0]["agent_id"] == str_id
        assert agents[0]["state"] == AgentLifecycleState.STOPPED.value
        assert agents[0]["activity_state"] == ActivityState.IDLE.value

        with agent_manager._lock:
            assert agent_manager._agents[str_id].state == AgentLifecycleState.STOPPED.value
            assert agent_manager._activity_state_by_agent[str_id] == ActivityState.IDLE
    finally:
        agent_manager.stop()


def test_full_snapshot_rebuilds_agent_set_and_broadcasts(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    """A full snapshot rebuilds the tracked set: new agents appear, absent ones are dropped,
    and a single chats_updated broadcast reflects the rebuilt set."""
    first = _agent_details("first-agent")
    agent_manager._handle_observe_event(make_full_agent_state_event([first]))
    assert {a.id for a in agent_manager.get_agents()} == {str(first.id)}

    q = broadcaster.register()
    second = _agent_details("second-agent")
    agent_manager._handle_observe_event(make_full_agent_state_event([second]))

    tracked_ids = {a.id for a in agent_manager.get_agents()}
    assert tracked_ids == {str(second.id)}
    assert str(first.id) not in tracked_ids

    raw = q.get_nowait()
    assert raw is not None
    msg = json.loads(raw)
    assert msg["type"] == "chats_updated"
    assert {chat["chat_id"] for chat in msg["chats"]} == {str(second.id)}


def _codex_model_entry(model: str, effort: str, *, priority: bool = False) -> CodexModel:
    """A ``model/list`` entry for the sidecar tests (id == model)."""
    return CodexModel.model_validate(
        {
            "id": model,
            "model": model,
            "displayName": model.upper(),
            "supportedReasoningEfforts": [{"reasoningEffort": effort}],
            "serviceTiers": [{"id": "priority"}] if priority else [],
        }
    )


def test_codex_model_options_is_none_without_a_cache_or_a_sidecar(agent_manager: AgentManager) -> None:
    # No in-memory set and no sidecar on disk -> empty (the chip renders nothing).
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX)
    session = agent_manager._build_session("agent-1", HarnessType.CODEX)
    assert session.switch_options() == ()


def test_codex_model_options_falls_back_to_the_sidecar_when_the_cache_is_empty(
    agent_manager: AgentManager,
) -> None:
    # Post-restart: the in-memory set is empty, so the option set is mapped from the persisted raw
    # sidecar -- the whole point of the fix (the chip resolves before the daemon reconnects).
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX)
    models = (_codex_model_entry("gpt-5.6-terra", "high", priority=True),)
    write_codex_model_options(get_codex_model_options_path(agent_manager._get_agent_state_dir("agent-1")), models)
    session = agent_manager._build_session("agent-1", HarnessType.CODEX)
    options = session.switch_options()
    assert [opt.id for opt in options] == ["gpt-5.6-terra"]


def test_codex_model_options_in_memory_cache_wins_over_the_sidecar(agent_manager: AgentManager) -> None:
    # Precedence: a live in-memory set always supersedes the on-disk fallback, so a reconnect's fresh
    # list is authoritative even when a (stale) sidecar exists.
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX)
    stale = (_codex_model_entry("gpt-old", "high"),)
    write_codex_model_options(get_codex_model_options_path(agent_manager._get_agent_state_dir("agent-1")), stale)
    live = codex_models_to_options((_codex_model_entry("gpt-5.6-terra", "high"),))
    session = agent_manager._build_session("agent-1", HarnessType.CODEX)
    session.note_offered_options(live)
    options = session.switch_options()
    assert [opt.id for opt in options] == ["gpt-5.6-terra"]


def test_offline_codex_chip_matches_the_persisted_selection_from_the_sidecar(agent_manager: AgentManager) -> None:
    # The end-to-end offline path: a valid persisted selection plus the raw sidecar (and no live
    # daemon / empty in-memory set) resolves the chip to the real model -- not the "unrecognized
    # model" shrug (matched is None).
    agent_id = "agent-1"
    _seed_agent(agent_manager, agent_id, harness=HarnessType.CODEX)
    state_dir = agent_manager._get_agent_state_dir(agent_id)
    state_path = get_model_state_path(HarnessType.CODEX, state_dir)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"model": "gpt-5.6-terra", "effort": "high", "fast": False}))
    write_codex_model_options(
        get_codex_model_options_path(state_dir), (_codex_model_entry("gpt-5.6-terra", "high", priority=True),)
    )

    # Without the sidecar the identity would match nothing (the pre-fix shrug); with it, the chip resolves.
    agent_manager._session_by_agent[agent_id] = agent_manager._build_session(agent_id, HarnessType.CODEX)
    assert agent_manager._session_by_agent[agent_id].switch_options() != ()
    agent_manager._recompute_model_choice(agent_id, broadcast_on_change=False)
    choice = agent_manager._agents[agent_id].model_choice
    assert choice is not None
    assert choice.identity.model_id == "gpt-5.6-terra"
    assert choice.matched is not None
    assert choice.matched.id == "gpt-5.6-terra"


# The shared model-state poller.


def test_model_state_poller_recomputes_and_broadcasts_when_the_state_file_changes(
    agent_manager: AgentManager,
    broadcaster: WebSocketBroadcaster,
) -> None:
    """One poller pass after a ``model_state.json`` write lands the choice on the wire."""
    agent_id = "agent-1"
    _seed_agent(agent_manager, agent_id, harness=HarnessType.CODEX)
    state_path = get_model_state_path(HarnessType.CODEX, agent_manager._get_agent_state_dir(agent_id))
    state_path.parent.mkdir(parents=True, exist_ok=True)

    # Settle the poller's stamps on the pre-write world, so the broadcast below is
    # attributable to the write alone (not to first-sighting derivation).
    agent_manager._model_state_poller.poll_once()
    client_queue = broadcaster.register()

    state_path.write_text(json.dumps({"model": "gpt-5.6-terra", "effort": "high", "fast": False}))
    agent_manager._model_state_poller.poll_once()

    choice = agent_manager._agents[agent_id].model_choice
    assert choice is not None
    assert choice.identity.model_id == "gpt-5.6-terra"
    msg = _last_chats_updated(_drain(client_queue))
    assert msg is not None
    assert msg["chats"][0]["active_agent"]["model_choice"] is not None

    # An unchanged file stays quiet: no further broadcast on the next pass.
    agent_manager._model_state_poller.poll_once()
    assert _last_chats_updated(_drain(client_queue)) is None


# Background tasks: the chat is busy while a live marker waits in its directory.


def _manager_reading_tasks(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, store: InMemoryChatRecordStore | None = None
) -> tuple[AgentManager, BackgroundTaskReader]:
    reader = BackgroundTaskReader(root=tmp_path / "background_tasks")
    manager = AgentManager.build(
        broadcaster,
        chat_files_root=tmp_path / "chats",
        chat_record_store=store if store is not None else InMemoryChatRecordStore(),
        background_tasks=reader,
    )
    return manager, reader


def _let_unclaimed_finished_tasks_lapse(manager: AgentManager) -> None:
    """Run the background-task poller passes after which a finished task's held removal goes with no turn to claim it."""
    for _ in range(_FINISHED_TASK_TURN_GRACE_PASSES):
        manager._background_tasks_poller.poll_once()


def test_a_marker_makes_an_idle_chat_background_on_the_next_poll_and_its_removal_idle_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        manager._background_tasks_poller.poll_once()
        client_queue = broadcaster.register()

        write_background_task_marker(reader, "agent-1", "task-1", os.getpid())
        manager._background_tasks_poller.poll_once()

        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.BACKGROUND
        assert snapshot.active_agent.is_busy
        assert [(task.id, task.description) for task in snapshot.active_agent.background_tasks] == [
            ("task-1", "Rebuild the worker image")
        ]
        pushed = _last_chats_updated(_drain(client_queue))
        assert pushed is not None and pushed["chats"][0]["status"] == "background"

        remove_background_task_marker(reader, "agent-1", "task-1")
        manager._background_tasks_poller.poll_once()

        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.IDLE
        assert not snapshot.active_agent.is_busy
        assert snapshot.active_agent.background_tasks == ()
    finally:
        manager.stop()


def test_only_a_harness_task_keeps_a_waiting_chat_from_ageing_toward_the_memory_shed(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A shed kills the chat's agent process. A ``run_in_background`` command outlives it and its report revives the
    chat, so its wait is no reason to protect the agent; one of the harness's own tasks dies with the process and
    never reports, so it is."""
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        write_background_task_marker(reader, "agent-1", "runner-task", os.getpid())
        manager._background_tasks_poller.poll_once()

        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.BACKGROUND]
        assert ChatId("agent-1") not in manager._oom_prioritizer._running

        write_background_task_marker(reader, "agent-1", "claude-task", os.getpid(), harness="claude")
        manager._background_tasks_poller.poll_once()

        assert ChatId("agent-1") in manager._oom_prioritizer._running

        manager.forget_finished_tasks("agent-1", HarnessType.CLAUDE, ("claude-task",))
        _let_unclaimed_finished_tasks_lapse(manager)

        assert ChatId("agent-1") not in manager._oom_prioritizer._running
    finally:
        manager.stop()


def test_a_chat_whose_runner_is_killed_reads_idle_on_the_next_poll(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A killed runner leaves its marker behind and changes no file; the busy chat's pid recheck after every pass
    is what notices."""
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    runner = subprocess.Popen(["sleep", "60"])
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        write_background_task_marker(reader, "agent-1", "task-1", runner.pid)
        manager._background_tasks_poller.poll_once()
        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.BACKGROUND]

        runner.kill()
        runner.wait()
        client_queue = broadcaster.register()
        manager._background_tasks_poller.poll_once()

        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.IDLE]
        pushed = _last_chats_updated(_drain(client_queue))
        assert pushed is not None and pushed["chats"][0]["active_agent"]["is_busy"] is False
        # The marker is the runner's to remove; the reader only stops counting it.
        assert (reader.chat_dir(ChatId("agent-1")) / "run_in_background-task-1.json").exists()
    finally:
        runner.kill()
        runner.wait()
        manager.stop()


def test_a_claude_task_its_transcript_reports_over_stops_counting_with_no_stop_hook(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A turn the user interrupts, or one that fails, runs no Stop hook, so the finished task's marker would stay
    live until Claude's next Stop, or its exit. The transcript's notice of its end removes it."""
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        write_background_task_marker(reader, "agent-1", "bg-done", os.getpid(), harness="claude")
        write_background_task_marker(reader, "agent-1", "bg-other", os.getpid(), harness="claude")
        manager._background_tasks_poller.poll_once()

        manager.forget_finished_tasks("agent-1", HarnessType.CLAUDE, ("bg-done",))
        _let_unclaimed_finished_tasks_lapse(manager)

        (snapshot,) = manager.get_chat_snapshots()
        assert [task.id for task in snapshot.active_agent.background_tasks] == ["bg-other"]
        assert not (reader.chat_dir(ChatId("agent-1")) / "harness-claude-bg-done.json").exists()

        manager.forget_finished_tasks("agent-1", HarnessType.CLAUDE, ("bg-other",))
        _let_unclaimed_finished_tasks_lapse(manager)

        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.IDLE
    finally:
        manager.stop()


def test_a_slow_marker_read_never_overwrites_a_newer_one(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    """Two recomputes of one chat (the poller's and a turn's end) each read the markers and store what they read.
    The read that started first must not land last with what is by then a stale answer."""
    _, files = _manager_reading_tasks(broadcaster, tmp_path)
    write_background_task_marker(files, "agent-1", "task-1", os.getpid())
    stale_answer = files.live_tasks(ChatId("agent-1"))
    first_read_started = threading.Event()
    release_first_read = threading.Event()
    answers = iter([stale_answer, ()])

    class _SequencedReader(BackgroundTaskReader):
        """Answers the first read late, with the markers as they were, and the second at once, with them gone."""

        def live_tasks(self, chat_id: ChatId) -> tuple[BackgroundTask, ...]:
            answer = next(answers)
            if answer:
                first_read_started.set()
                release_first_read.wait(timeout=10)
            return answer

    manager = AgentManager.build(
        broadcaster,
        chat_files_root=tmp_path / "chats",
        chat_record_store=InMemoryChatRecordStore(),
        background_tasks=_SequencedReader(root=files.root),
    )
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        slow = threading.Thread(target=manager._recompute_background_tasks, args=(ChatId("agent-1"),))
        slow.start()
        assert first_read_started.wait(timeout=10)
        fresh = threading.Thread(target=manager._recompute_background_tasks, args=(ChatId("agent-1"),))
        fresh.start()
        fresh.join(timeout=0.5)
        release_first_read.set()
        slow.join(timeout=10)
        fresh.join(timeout=10)

        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.IDLE
    finally:
        release_first_read.set()
        manager.stop()


def test_a_turn_that_ends_to_wait_is_published_with_its_wait_never_idle_in_between(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude's Stop hook writes the task markers before mngr clears the ``active`` marker. The recompute that reads
    the turn's end reads the chat's markers too, so the end goes out as ``background`` without waiting for the
    poller: an ``idle`` push in between would mark the chat done."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING")
        manager._ensure_activity_tracking("agent-1")
        manager.update_session_events(
            "agent-1", [{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z", "content": "go"}]
        )
        (state_dir / "active").touch()
        manager._recompute_activity_state("agent-1", broadcast_on_change=False)
        manager._background_tasks_poller.poll_once()
        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.WORKING]
        client_queue = broadcaster.register()

        write_background_task_marker(reader, "agent-1", "task-1", os.getpid())
        (state_dir / "active").unlink()
        manager._recompute_activity_state("agent-1", broadcast_on_change=True)

        pushed = [message for message in _drain(client_queue) if message.get("type") == "chats_updated"]
        assert [message["chats"][0]["status"] for message in pushed] == ["background"]
    finally:
        manager.stop()


def test_a_finished_tasks_notice_goes_out_with_the_turn_it_starts_never_idle_in_between(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude writes a finished task's notice a moment before the turn it starts reads as in flight. Removing the
    marker at the notice would publish the waiting chat as ``idle`` until that turn shows, marking it done; the
    removal waits for the turn and goes out with it."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING")
        manager._ensure_activity_tracking("agent-1")
        write_background_task_marker(reader, "agent-1", "bg-1", os.getpid(), harness="claude")
        manager._background_tasks_poller.poll_once()
        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.BACKGROUND]
        client_queue = broadcaster.register()

        manager.forget_finished_tasks("agent-1", HarnessType.CLAUDE, ("bg-1",))
        manager.update_session_events(
            "agent-1",
            [{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z", "content": "<task-notification>"}],
        )
        (state_dir / "active").touch()
        manager._recompute_activity_state("agent-1", broadcast_on_change=True)

        pushed = [message for message in _drain(client_queue) if message.get("type") == "chats_updated"]
        assert [message["chats"][0]["status"] for message in pushed] == ["working"]
        assert pushed[0]["chats"][0]["active_agent"]["background_tasks"] == []
        assert not (reader.chat_dir(ChatId("agent-1")) / "harness-claude-bg-1.json").exists()
    finally:
        manager.stop()


def test_a_finished_tasks_notice_that_starts_no_turn_still_ends_the_wait(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A task the user stops from Claude's own task list writes its notice and starts no turn, so its held removal
    goes a few poller passes later rather than leaving the chat waiting on it until the next turn."""
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        write_background_task_marker(reader, "agent-1", "bg-1", os.getpid(), harness="claude")
        manager._background_tasks_poller.poll_once()

        manager.forget_finished_tasks("agent-1", HarnessType.CLAUDE, ("bg-1",))
        for _ in range(_FINISHED_TASK_TURN_GRACE_PASSES - 1):
            manager._background_tasks_poller.poll_once()
        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.BACKGROUND]
        manager._background_tasks_poller.poll_once()

        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.IDLE]
        assert not (reader.chat_dir(ChatId("agent-1")) / "harness-claude-bg-1.json").exists()
    finally:
        manager.stop()


def test_a_turn_the_transcript_ends_before_its_hooks_do_reads_working_until_they_close_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude writes its final message, then runs its Stop hooks: one records the background task the turn started,
    and only after them is the ``active`` marker cleared. Read at the final message, the chat must not be idle (it
    would be marked done); it stays working until the harness closes the turn, and nothing but the poller's pass
    has to notice that close."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING")
        manager._ensure_activity_tracking("agent-1")
        manager.update_session_events(
            "agent-1", [{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z", "content": "go"}]
        )
        (state_dir / "active").touch()
        manager._recompute_activity_state("agent-1", broadcast_on_change=False)
        manager._background_tasks_poller.poll_once()
        client_queue = broadcaster.register()

        manager.update_session_events(
            "agent-1", [{"type": "assistant_message", "timestamp": "2026-07-28T00:00:05Z", "content": "started"}]
        )
        manager._recompute_activity_state("agent-1", broadcast_on_change=True)
        write_background_task_marker(reader, "agent-1", "task-1", os.getpid(), harness="claude")
        manager._background_tasks_poller.poll_once()
        (state_dir / "active").unlink()
        manager._background_tasks_poller.poll_once()

        pushed = [message for message in _drain(client_queue) if message.get("type") == "chats_updated"]
        statuses = [message["chats"][0]["status"] for message in pushed]
        assert "idle" not in statuses
        assert statuses[0] == "working"
        assert statuses[-1] == "background"
    finally:
        manager.stop()


def test_a_turns_end_is_reported_once_and_only_after_its_harness_has_closed_the_turn(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude's transcript ends a turn before its Stop hooks have run. The listener that works out the chat's
    suggestions hears the end only once the ``active`` marker is gone, so it never reads a chat still closing."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager, _reader = _manager_reading_tasks(broadcaster, tmp_path)
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    ended_chat_ids: list[ChatId] = []
    manager.set_turn_end_listener(ended_chat_ids.append)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING")
        manager._ensure_activity_tracking("agent-1")
        manager.update_session_events(
            "agent-1", [{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z", "content": "go"}]
        )
        (state_dir / "active").touch()
        manager._recompute_activity_state("agent-1", broadcast_on_change=False)
        manager.update_session_events(
            "agent-1", [{"type": "assistant_message", "timestamp": "2026-07-28T00:00:05Z", "content": "done"}]
        )
        manager._recompute_activity_state("agent-1", broadcast_on_change=False)
        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.WORKING]
        assert ended_chat_ids == []

        (state_dir / "active").unlink()
        manager._recompute_activity_state("agent-1", broadcast_on_change=False)
        manager._recompute_activity_state("agent-1", broadcast_on_change=False)

        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.IDLE]
        assert ended_chat_ids == [ChatId("agent-1")]
    finally:
        manager.stop()


def test_an_observe_event_during_a_closing_turn_keeps_it_closing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every observe event rebuilds the tracked agents from the stream's payload, which carries no activity. A turn
    still closing when one lands must not come out of it idle, or the chat is marked done before its wait is known."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    manager, _reader = _manager_reading_tasks(broadcaster, tmp_path)
    agent = _agent_details("chat-1", labels={"user_created": "true"})
    agent_id = str(agent.id)
    state_dir = tmp_path / "agents" / agent_id
    state_dir.mkdir(parents=True)
    try:
        manager._handle_observe_event(make_agent_state_event(agent))
        manager.update_session_events(
            agent_id, [{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z", "content": "go"}]
        )
        (state_dir / "active").touch()
        manager.update_session_events(
            agent_id, [{"type": "assistant_message", "timestamp": "2026-07-28T00:00:05Z", "content": "started"}]
        )
        manager._recompute_activity_state(agent_id, broadcast_on_change=False)
        assert [snapshot.status for snapshot in manager.get_chat_snapshots()] == [ChatStatus.WORKING]
        client_queue = broadcaster.register()

        manager._handle_observe_event(make_agent_state_event(agent))

        pushed = [message for message in _drain(client_queue) if message.get("type") == "chats_updated"]
        assert [message["chats"][0]["status"] for message in pushed] == ["working"]
        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.active_agent.is_busy
    finally:
        manager.stop()


def test_a_turn_in_flight_reads_working_with_its_pending_tasks_listed(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", activity_state=ActivityState.TOOL_RUNNING)
        write_background_task_marker(reader, "agent-1", "task-1", os.getpid())
        manager._background_tasks_poller.poll_once()

        snapshot = manager.get_chat_snapshot("agent-1")
        assert snapshot is not None
        assert snapshot.status is ChatStatus.WORKING
        assert snapshot.active_agent.is_busy
        assert len(snapshot.active_agent.background_tasks) == 1
    finally:
        manager.stop()


def test_a_chats_successor_carries_the_wait_its_predecessor_started(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The markers are the chat's, under its id: after a handoff nothing moves, and the successor reads them."""
    store = InMemoryChatRecordStore()
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path, store)
    first, second = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    try:
        seed_agent_state(manager, first, name="archived-1-Chat-1", state="STOPPED")
        seed_agent_state(
            manager,
            second,
            name="Chat-1",
            state="WAITING",
            labels={"chat_id": first, "chat_seq": "2"},
            activity_state=ActivityState.IDLE,
        )
        store.write(make_two_member_chat_record(first, second))
        manager.refresh_chat_records()
        write_background_task_marker(reader, first, "task-1", os.getpid())

        watched = manager._list_background_task_dirs()
        assert watched[second] == reader.chat_dir(ChatId(first))
        assert first not in watched
        manager._background_tasks_poller.poll_once()

        (snapshot,) = manager.get_chat_snapshots()
        assert (snapshot.chat_id, snapshot.active_agent.agent_id) == (first, second)
        assert snapshot.status is ChatStatus.BACKGROUND
        successor = manager.busy_state_of_agent(second, {"chat_id": first})
        assert (successor.chat_id, successor.is_busy, len(successor.background_tasks)) == (first, True, 1)
        archived = manager.busy_state_of_agent(first, {})
        assert (archived.chat_id, archived.is_busy, archived.background_tasks) == (first, False, ())
    finally:
        manager.stop()


def test_a_manager_without_a_reader_watches_no_marker_directory(agent_manager: AgentManager) -> None:
    _seed_agent(agent_manager, "agent-1")
    assert agent_manager._list_background_task_dirs() == {}
    assert not agent_manager.busy_state_of_agent("agent-1", {}).is_busy


def test_tracking_many_agents_spawns_no_per_agent_threads(
    agent_manager: AgentManager,
    tmp_path: Path,
) -> None:
    """Folding a snapshot full of agents must not grow the thread count."""
    agents = [_agent_details(f"threadless-{i}") for i in range(8)]
    for agent in agents:
        (tmp_path / "agents" / str(agent.id)).mkdir(parents=True)

    threads_before = set(threading.enumerate())
    agent_manager._handle_observe_event(make_full_agent_state_event(agents))
    assert len(agent_manager.get_agents()) == 8

    new_threads = set(threading.enumerate()) - threads_before
    assert new_threads == set(), f"Tracking agents spawned threads: {[t.name for t in new_threads]}"


def test_list_model_state_paths_follows_a_harness_heal(agent_manager: AgentManager) -> None:
    """The poller's path set is re-resolved from ground truth, so an agent first tracked
    under the default-harness guess is polled at its REAL state path once observe reports
    the true harness."""
    agent_id = "agent-1"
    _seed_agent(agent_manager, agent_id, harness=HarnessType.CLAUDE)
    state_dir = agent_manager._get_agent_state_dir(agent_id)
    assert agent_manager._list_model_state_paths() == {agent_id: get_model_state_path(HarnessType.CLAUDE, state_dir)}

    _seed_agent(agent_manager, agent_id, harness=HarnessType.CODEX)
    assert agent_manager._list_model_state_paths() == {agent_id: get_model_state_path(HarnessType.CODEX, state_dir)}


def test_a_codex_pick_checked_only_against_the_set_its_agent_last_had_is_not_rejected_for_good(
    agent_manager: AgentManager,
) -> None:
    """A codex agent restarted on another account answers for its options only once its daemon is up; until then
    the pick is checked against the set the agent was offered before, which may lack a model the new account has.
    That is a refusal worth trying again, while a pick outside a set that is known is rejected for good."""
    _seed_agent(agent_manager, "agent-codex", harness=HarnessType.CODEX)
    write_codex_model_options(
        get_codex_model_options_path(agent_manager._get_agent_state_dir("agent-codex")),
        (_codex_model_entry("gpt-5.5", "high"),),
    )
    codex_info = agent_manager.get_agent_info_by_id("agent-codex")
    assert codex_info is not None
    with pytest.raises(ModelApplyError) as refused:
        agent_manager.apply_model_pick(codex_info, ModelPick(model_id="gpt-5.6-terra", effort="high"))
    assert not isinstance(refused.value, ModelPickRejectedError)

    _seed_agent(agent_manager, "agent-claude")
    claude_info = agent_manager.get_agent_info_by_id("agent-claude")
    assert claude_info is not None
    with pytest.raises(ModelPickRejectedError):
        agent_manager.apply_model_pick(claude_info, ModelPick(model_id="gpt-5.6-terra", effort="high"))


def test_a_pick_for_an_antigravity_agent_is_held_for_its_worker_to_type(agent_manager: AgentManager) -> None:
    """A new antigravity chat's pick is applied like any other harness's, by the command its worker types."""
    _seed_agent(agent_manager, "agent-agy", harness=HarnessType.ANTIGRAVITY)
    agy_info = agent_manager.get_agent_info_by_id("agent-agy")
    assert agy_info is not None
    drop_tracker(agy_info.id)

    agent_manager.apply_model_pick(agy_info, ModelPick(model_id="gemini-3.8-flash", effort="low"))

    tracker = get_tracker(agy_info.id, agy_info.agent_state_dir / OUTBOX_FILENAME, "")
    assert tracker.model_command() == "/model gemini-3.8-flash-low"


def _capture_prioritizer_writes(manager: AgentManager, pids: dict[str, int]) -> list[tuple[int, int]]:
    """Swap in an OOM prioritizer that captures its band writes, and return the log.

    Wired to the manager's own ``get_chat_ids`` / ``_read_active_process_started_at``
    (the collaborators under test) but to a fake pid resolver and a capturing
    ``set_adj``, so the manager's real seeding and lifecycle paths are exercised
    without touching ``/proc``.
    """
    writes: list[tuple[int, int]] = []
    manager._oom_prioritizer = ChatOomPrioritizer(
        list_chat_ids=manager.get_chat_ids,
        resolve_pids_by_chat_id=lambda cids: {cid: [pids[cid]] for cid in cids if cid in pids},
        set_adj=lambda pid, adj: (writes.append((pid, adj)), True)[1],
        resolve_process_started_at=manager._read_active_process_started_at,
    )
    return writes


def test_seeding_recovers_chat_message_recency_from_the_message_stamps(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A restarted chat app recovers which chats were recently messaged.

    The prioritizer's recency state is in-memory, so on restart it is re-seeded
    from the durable message stamps. Without that, every chat would look
    never-messaged and start aging from its process-start time.
    """
    stamps_path = tmp_path / "last_messaged.json"
    older = _agent_details("older-chat", labels={"user_created": "true"})
    newer = _agent_details("newer-chat", labels={"user_created": "true"})
    now = time.time()
    previous_run = MessageStampStore(path=stamps_path)
    previous_run.record(ChatId(older.id), at=now - 60 * 60)
    previous_run.record(ChatId(newer.id), at=now - 30 * 60)

    manager = AgentManager.build(broadcaster, message_stamps=MessageStampStore(path=stamps_path))
    try:
        manager._handle_observe_event(make_full_agent_state_event([older, newer]))
        writes = _capture_prioritizer_writes(manager, {str(older.id): 10, str(newer.id): 20})
        manager._seed_oom_prioritizer()
        manager._oom_prioritizer.reapply()
    finally:
        manager.stop()

    latest = {pid: adj for pid, adj in writes}
    # The more recently messaged chat outranks the other, which only holds if the
    # stamps were found and ordered.
    assert latest[20] < latest[10]


def test_message_stamps_follow_the_chats_they_stamp(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    """A send stamps the chat on disk and in its snapshot, and a destroyed chat's stamp goes with it."""
    stamps_path = tmp_path / "last_messaged.json"
    chat = _agent_details("chat", labels={"user_created": "true"})
    chat_id = ChatId(str(chat.id))
    manager = AgentManager.build(broadcaster, message_stamps=MessageStampStore(path=stamps_path))
    try:
        manager._handle_observe_event(make_full_agent_state_event([chat]))
        assert [snapshot.last_messaged_at for snapshot in manager.get_chat_snapshots()] == [None]
        manager.record_message_sent(chat_id)
        stamps = MessageStampStore(path=stamps_path).read()
        assert set(stamps) == {str(chat.id)}
        assert [snapshot.last_messaged_at for snapshot in manager.get_chat_snapshots()] == [stamps[chat_id]]
        snapshot = manager.get_chat_snapshot(chat_id)
        assert snapshot is not None and snapshot.last_messaged_at == stamps[chat_id]
        manager.remove_agent(str(chat.id))
        assert MessageStampStore(path=stamps_path).read() == {}
    finally:
        manager.stop()


def _age_process_start_marker(manager: AgentManager, agent_id: str, seconds_ago: float) -> None:
    """Backdate the agent's ``claude_process_started`` marker, so it reads as idle."""
    state_dir = manager._get_agent_state_dir(agent_id)
    state_dir.mkdir(parents=True, exist_ok=True)
    marker = state_dir / "claude_process_started"
    marker.touch()
    old = time.time() - seconds_ago
    os.utime(marker, (old, old))


def test_observe_events_exempt_a_running_chat_from_aging_out(agent_manager: AgentManager) -> None:
    """A chat mid-turn stays below the worker band however long it has been idle.

    The observe stream is the prioritizer's only view of a chat messaged outside
    the workspace UI, so this is what keeps such a chat -- e.g. one running a long
    task another agent kicked off -- from being shed mid-task.
    """
    chat = _agent_details("busy-chat", labels={"user_created": "true"}, state=AgentLifecycleState.RUNNING)
    chat_id = str(chat.id)
    agent_manager._handle_observe_event(make_full_agent_state_event([chat]))
    _age_process_start_marker(agent_manager, chat_id, seconds_ago=3 * 24 * 3600)
    writes = _capture_prioritizer_writes(agent_manager, {chat_id: 10})

    agent_manager._handle_observe_event(make_full_agent_state_event([chat]))
    assert writes, "a running chat should have been re-tagged from the observe event"
    assert writes[-1][1] < bands.WORKER_AGENT

    # The turn ends; the chat is no longer exempt, but the turn's end counts as
    # engagement, so it resumes aging from now rather than from three days ago.
    stopped = _agent_details(
        "busy-chat", agent_id=chat.id, labels={"user_created": "true"}, state=AgentLifecycleState.WAITING
    )
    agent_manager._handle_observe_event(make_full_agent_state_event([stopped]))
    assert writes[-1][1] == bands.CHAT_AGENT_BASE


def test_session_cache_heals_when_the_real_harness_arrives(agent_manager: AgentManager, tmp_path: Path) -> None:
    """Tracking can start before observe reports the agent (the create path), caching a
    DEFAULT-harness session; the first caller that knows the real harness must replace it,
    or a codex agent would send through mngr's file API forever."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    # Tracking starts with no _agents entry -> the claude default guess.
    agent_manager._ensure_activity_tracking("agent-1")
    assert agent_manager._session_by_agent["agent-1"].harness is HarnessType.CLAUDE
    # The observe stream catches up: the agent is codex; re-tracking heals both caches.
    _seed_agent(agent_manager, "agent-1", harness=HarnessType.CODEX)
    agent_manager._ensure_activity_tracking("agent-1")
    assert agent_manager._session_by_agent["agent-1"].harness is HarnessType.CODEX
    assert isinstance(agent_manager._activity_tracker_by_agent["agent-1"], CodexActivityTracker)


def test_stop_activity_tracking_keeps_the_sending_records(agent_manager: AgentManager, tmp_path: Path) -> None:
    """A transient discovery blip quiesces the session without destroying it: an in-flight
    Sending record must survive so a stop after the blip still returns the text (A4) --
    the same lifetime the watcher registry has."""
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    session = agent_manager._session_by_agent["agent-1"]
    assert isinstance(session, FileHarnessSession)
    session._sending.record("t-inflight", "caught mid-send")

    agent_manager._stop_activity_tracking("agent-1")
    assert agent_manager._session_by_agent["agent-1"] is session
    assert session.in_flight_block() == "caught mid-send"


def test_remove_agent_evicts_the_watcher(agent_manager: AgentManager) -> None:
    """A destroyed agent's watcher is evicted along with its tracking state."""
    evicted: list[str] = []
    agent_manager.set_watcher_eviction_callback(evicted.append)
    agent = _agent_details("doomed-agent")
    agent_manager._handle_observe_event(make_agent_state_event(agent))

    agent_manager.remove_agent(str(agent.id))
    assert evicted == [str(agent.id)]


def _append_claude_user_message(session_file: Path, uuid: str, content: str) -> None:
    line = {
        "type": "user",
        "uuid": uuid,
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {"role": "user", "content": content},
    }
    with session_file.open("a") as f:
        f.write(json.dumps(line) + "\n")


def _wait_for_streamed_content(stream: "queue.Queue[dict[str, Any] | None]", content: str) -> bool:
    """Whether an event carrying ``content`` reaches the stream within the timeout."""
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            event = stream.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            return False
        if event is not None and event.get("content") == content:
            return True
    return False


def _watched_running_chat(
    agent_manager: AgentManager, tmp_path: Path, name: str
) -> tuple[ChatAppState, AgentDetails, AgentDetails, Path]:
    """A running chat as the observer lists it, its transcript watched.

    Returns the state holding the watcher, the agent's running and stopped details, and its session file.
    """
    state = build_test_state(agent_manager=agent_manager)
    agent = _agent_details(name)
    stopped = agent.model_copy_update(to_update(agent.field_ref().state, AgentLifecycleState.STOPPED))
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    agent_info, session_file = make_agent_fixture(tmp_path, agent_id=str(agent.id))
    state.get_or_create_watcher(agent_info)
    return state, agent, stopped, session_file


def test_a_chat_nobody_streams_is_released_at_the_observe_event_reporting_its_stop(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state, _agent, stopped, _session_file = _watched_running_chat(agent_manager, tmp_path, "stoppable-agent")
    try:
        agent_manager._handle_observe_event(make_agent_state_event(stopped))

        assert state.watchers == {}
    finally:
        state.shutdown()


def test_a_streamed_chat_keeps_streaming_through_a_momentary_stop(agent_manager: AgentManager, tmp_path: Path) -> None:
    """The observer can report a live agent dead for a moment, and the open stream is fed only by the
    chat's watcher, so the watcher has to outlive the report or the page silently stops receiving events."""
    state, agent, stopped, session_file = _watched_running_chat(agent_manager, tmp_path, "renamed-mid-turn")
    try:
        watcher = state.watchers[str(agent.id)]
        stream = state.event_queues.register(str(agent.id))

        agent_manager._handle_observe_event(make_agent_state_event(stopped))
        agent_manager._handle_observe_event(make_agent_state_event(agent))

        assert state.watchers == {str(agent.id): watcher}
        _append_claude_user_message(session_file, "u2", "written after the stop")
        assert _wait_for_streamed_content(stream, "written after the stop")
    finally:
        state.shutdown()


def test_a_chat_that_stops_while_streamed_is_released_at_the_first_observe_event_after_its_stream_closes(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state, agent, stopped, _session_file = _watched_running_chat(agent_manager, tmp_path, "stopped-while-viewed")
    try:
        stream = state.event_queues.register(str(agent.id))

        agent_manager._handle_observe_event(make_agent_state_event(stopped))
        assert set(state.watchers) == {str(agent.id)}

        state.event_queues.unregister(str(agent.id), stream)
        agent_manager._handle_observe_event(make_agent_state_event(stopped))
        assert state.watchers == {}
    finally:
        state.shutdown()


def test_a_stopped_chat_read_after_its_stop_is_released_at_the_next_observe_event(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """A read after the stop rebuilds the stopped chat's transcript; with nobody streaming the
    chat, the next observe event's release drops it again."""
    state = build_test_state(agent_manager=agent_manager)
    agent = _agent_details("read-after-stop")
    stopped = agent.model_copy_update(to_update(agent.field_ref().state, AgentLifecycleState.STOPPED))
    agent_manager._handle_observe_event(make_agent_state_event(agent))
    agent_manager._handle_observe_event(make_agent_state_event(stopped))
    try:
        state.get_or_create_watcher(
            AgentInfo(
                id=str(agent.id),
                name=str(agent.name),
                state="STOPPED",
                agent_state_dir=tmp_path / "agent_state",
                claude_config_dir=tmp_path / "claude_config",
            )
        )
        assert set(state.watchers) == {str(agent.id)}

        agent_manager._handle_observe_event(make_agent_state_event(stopped))

        assert state.watchers == {}
    finally:
        state.shutdown()


def test_note_agent_alive_flips_a_dead_state_to_waiting(agent_manager: AgentManager) -> None:
    """After this server starts an agent itself, the tracked state reflects the revival
    immediately: the observe stream only notices a revival on its five-minute full
    snapshot (a stopped agent has no pid to watch), which left the chat reading dead
    for minutes while the agent was demonstrably up."""
    _seed_agent(agent_manager, "revived", state="DONE")
    agent_manager.note_agent_alive("revived")
    revived = agent_manager.get_agent_by_id("revived")
    assert revived is not None
    assert revived.state == "WAITING"
    assert agent_manager.is_agent_alive("revived")


def test_note_agent_alive_leaves_live_and_unknown_states_alone(agent_manager: AgentManager) -> None:
    """Only a positively-dead state is corrected: RUNNING must not be demoted to WAITING
    (the fold would lose a turn in flight), UNKNOWN is non-evidence, and an untracked id
    is not something to invent a record for."""
    _seed_agent(agent_manager, "busy", state="RUNNING")
    agent_manager.note_agent_alive("busy")
    busy = agent_manager.get_agent_by_id("busy")
    assert busy is not None
    assert busy.state == "RUNNING"

    _seed_agent(agent_manager, "unseen", state="UNKNOWN")
    agent_manager.note_agent_alive("unseen")
    unseen = agent_manager.get_agent_by_id("unseen")
    assert unseen is not None
    assert unseen.state == "UNKNOWN"

    agent_manager.note_agent_alive("never-tracked")
    assert agent_manager.get_agent_by_id("never-tracked") is None


def test_a_filed_permission_request_is_pending_until_its_verdict_lands(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The chat row's ``attention`` status: a filed request with no resolution yet, and each flip of it is
    announced as ``chats_updated`` even though the activity state never moved."""
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    listener = broadcaster.register()
    try:
        agent_manager.update_session_events(
            "agent-1",
            [{"type": "tool_result", "tool_call_id": "x", "permission_request": {"request_id": "evt-1"}}],
        )
        assert agent_manager.has_pending_permission(ChatId("agent-1"))
        filed = _last_chats_updated(_drain(listener))
        assert filed is not None
        assert [chat["status"] for chat in filed["chats"]] == ["attention"]

        agent_manager.update_session_events(
            "agent-1",
            [
                {
                    "type": "user_message",
                    "content": "(resolution: granted, request_id: evt-1)",
                    "display": "permission_resolution",
                    "request_id": "evt-1",
                }
            ],
        )
        assert not agent_manager.has_pending_permission(ChatId("agent-1"))
        # The verdict is a user turn, so the agent is working again rather than idle.
        settled = _last_chats_updated(_drain(listener))
        assert settled is not None
        assert [chat["status"] for chat in settled["chats"]] == ["working"]
    finally:
        agent_manager.stop()


def test_a_filed_permission_request_sets_its_onboarding_marker_once_whichever_chat_filed_it(
    agent_manager: AgentManager,
) -> None:
    """The marker records that a request was ever filed, settled since or not, and by any agent the app reads,
    tracked for activity or not. Once written it is left alone, so a transcript read again does not refresh it."""
    marker_path = Path(os.environ[MARKER_DIR_ENV]) / Marker.PERMISSION_REQUEST_FILED.value
    filed_and_settled = [
        {"type": "tool_result", "tool_call_id": "x", "permission_request": {"request_id": "evt-1"}},
        {"type": "user_message", "content": "ok", "display": "permission_resolution", "request_id": "evt-1"},
    ]
    try:
        agent_manager.update_session_events("agent-1", [{"type": "tool_result", "tool_call_id": "x"}])
        agent_manager.update_session_events(
            "agent-1", [{"type": "tool_result", "permission_request": "not a request"}]
        )
        assert not is_marked(Marker.PERMISSION_REQUEST_FILED)

        agent_manager.update_session_events("agent-untracked", filed_and_settled)

        assert is_marked(Marker.PERMISSION_REQUEST_FILED)
        long_ago = time.time() - 3600
        os.utime(marker_path, (long_ago, long_ago))

        agent_manager.update_session_events("agent-1", filed_and_settled)

        assert marker_path.stat().st_mtime == pytest.approx(long_ago)
    finally:
        agent_manager.stop()


def test_a_permission_marker_that_cannot_be_written_is_tried_again_at_the_next_filed_request(
    agent_manager: AgentManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filed = [{"type": "tool_result", "tool_call_id": "x", "permission_request": {"request_id": "evt-1"}}]
    marker_directory = os.environ[MARKER_DIR_ENV]
    block_onboarding_markers(tmp_path, monkeypatch)
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    try:
        agent_manager.update_session_events("agent-1", filed)

        # The read goes on as it would have: the request is pending all the same.
        assert agent_manager.has_pending_permission(ChatId("agent-1"))

        monkeypatch.setenv(MARKER_DIR_ENV, marker_directory)
        assert not is_marked(Marker.PERMISSION_REQUEST_FILED)
        agent_manager.update_session_events("agent-1", filed)

        assert is_marked(Marker.PERMISSION_REQUEST_FILED)
    finally:
        agent_manager.stop()


def test_a_result_without_a_filed_request_leaves_nothing_pending(agent_manager: AgentManager, tmp_path: Path) -> None:
    (tmp_path / "agents" / "agent-1").mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1")
    agent_manager._ensure_activity_tracking("agent-1")
    try:
        agent_manager.update_session_events("agent-1", [{"type": "tool_result", "tool_call_id": "x"}])
        assert not agent_manager.has_pending_permission(ChatId("agent-1"))
    finally:
        agent_manager.stop()


def test_the_agent_list_is_known_after_the_first_full_snapshot(agent_manager: AgentManager) -> None:
    assert not agent_manager.is_agent_list_known()
    agent_manager._handle_observe_event(make_full_agent_state_event([]))
    assert agent_manager.is_agent_list_known()


def test_observe_events_feed_the_auto_open_reactor(
    broadcaster: WebSocketBroadcaster, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The first listing seeds (a labeled chat the ledger does not name is owed its tab), every
    labeled agent that appears afterwards is opened, and a removed one is forgotten."""
    monkeypatch.setenv("MNGR_AGENT_ID", "test-agent-id")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", "/tmp/test-work")
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    shell = FakeShell(clients=[connected_client("c1")])
    reactor = AutoOpenReactor(ledger=AutoOpenLedger(path=None), shell=shell)
    manager = AgentManager.build(broadcaster, auto_open=reactor)
    at_start = _agent_details("update-self-1", labels={"auto_open": "true"})
    plain = _agent_details("chat-1", labels={"user_created": "true"})

    manager._handle_observe_event(make_full_agent_state_event([at_start, plain]))
    reactor.flush()

    assert [(request.path, request.client) for request in shell.shows] == [(f"/?chat={at_start.id}", "c1")]
    assert not reactor.ledger.is_delivered(ChatId(plain.id))

    appeared = _agent_details("assist-new", labels={"assist": "true", "auto_open": "true"})
    manager._handle_observe_event(make_agent_state_event(appeared))
    reactor.flush()
    assert (shell.shows[-1].path, shell.shows[-1].client) == (f"/?chat={appeared.id}", "c1")
    assert reactor.ledger.is_delivered(ChatId(appeared.id))

    manager._handle_observe_event(make_agent_removed_event(appeared.id, appeared.name, appeared.host.id))
    assert not reactor.ledger.is_delivered(ChatId(appeared.id))


class _UnremovableChatRecordStore(InMemoryChatRecordStore):
    """A store whose records cannot be deleted: what a read-only chat folder looks like to the file store."""

    def delete(self, chat_id: ChatId) -> None:
        raise ChatRecordError(f"chat record folder for {chat_id} could not be removed")


def _recorded_chat(
    broadcaster: WebSocketBroadcaster,
    mngr_binary: str | None = None,
    store: InMemoryChatRecordStore | None = None,
    archived_state: str = "STOPPED",
    is_secondary: bool = False,
) -> tuple[AgentManager, InMemoryChatRecordStore, str, str]:
    """A manager tracking a chat that moved from ``first`` (archived, ``archived_state``) to ``second`` (running)."""
    store = store if store is not None else InMemoryChatRecordStore()
    manager = AgentManager.build(
        broadcaster,
        chat_record_store=store,
        mngr_binary=mngr_binary if mngr_binary is not None else "mngr",
        is_secondary=is_secondary,
    )
    first, second = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    seed_agent_state(
        manager,
        first,
        name=f"archived-1-Chat-1-{first}",
        state=archived_state,
        labels={
            "account": "acct-1",
            "archived_at": "2026-09-01T13:01:00+00:00",
            "display_name": "Chat 1 (archived 1)",
        },
    )
    seed_agent_state(
        manager,
        second,
        name="Chat-1",
        labels={"account": "acct-2", "display_name": "Chat 1", "chat_id": first, "chat_seq": "2"},
        harness=HarnessType.CODEX,
    )
    store.write(make_two_member_chat_record(first, second))
    manager.refresh_chat_records()
    return manager, store, first, second


def test_a_recorded_chat_lists_once_under_its_first_agent_with_its_members_in_order(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager, _store, first, second = _recorded_chat(broadcaster)
    try:
        snapshots = manager.get_chat_snapshots()
        assert [snapshot.chat_id for snapshot in snapshots] == [first]
        (snapshot,) = snapshots
        assert snapshot.agent_ids == (first, second)
        assert snapshot.active_agent.agent_id == second
        assert snapshot.active_agent.harness is HarnessType.CODEX
        assert (snapshot.name, snapshot.title) == ("Chat-1", "Chat 1")
        assert snapshot.handoff is None
        # The chat is addressed by its own id only; an archived member's id names no chat.
        assert manager.get_chat_snapshot(first) == snapshot
        assert manager.get_chat_snapshot(second) is None
        active = manager.get_active_agent_info(ChatId(first))
        assert active is not None and active.id == second
        assert manager.get_active_agent_info(ChatId(second)) is None
        assert manager.get_chat_ids() == [ChatId(first)]
    finally:
        manager.stop()


def test_a_moved_chat_is_marked_read_in_the_app_as_the_agent_it_runs_on_now(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager, _store, first, second = _recorded_chat(broadcaster)
    try:
        assert manager.current_agent_id_of_chat(ChatId(first)) == second
        assert manager.current_agent_id_of_chat(ChatId(second)) is None
    finally:
        manager.stop()


def test_a_recorded_chats_segments_follow_the_record_and_skip_an_agent_mngr_no_longer_lists(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager, store, first, second = _recorded_chat(broadcaster)
    try:
        segments = manager.get_chat_segments(ChatId(first))
        assert segments is not None
        assert [(s.agent.id, s.seq, s.is_active, s.recorded_event_count) for s in segments] == [
            (first, 1, False, 7),
            (second, 2, True, None),
        ]
        assert manager.get_chat_segments(ChatId(second)) is None

        # An archived member mngr has forgotten leaves a gap; a forgotten active agent leaves no chat.
        manager.remove_agent(first)
        remaining = manager.get_chat_segments(ChatId(first))
        assert remaining is not None and [s.agent.id for s in remaining] == [second]
        manager.remove_agent(second)
        assert manager.get_chat_segments(ChatId(first)) is None
        assert manager.get_chat_snapshots() == []
        # Nothing here destroyed the chat, so its record stands.
        assert store.read(ChatId(first)) is not None
    finally:
        manager.stop()


def test_a_sign_in_restarts_only_the_live_agents_on_the_account(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    # A stopped agent picks up the new credentials when it next starts, so only live ones restart;
    # an unobserved one is not known to be stopped, so it counts as live.
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    account = f"acct-{uuid4().hex}"
    agent_state_by_name = {
        "Running-Chat": "RUNNING",
        "Waiting-Chat": "WAITING",
        "Stopped-Chat": "STOPPED",
        "Done-Chat": "DONE",
        "Unobserved-Chat": "UNKNOWN",
    }
    for name, state in agent_state_by_name.items():
        seed_agent_state(manager, f"agent-{uuid4().hex}", name=name, state=state, labels={"account": account})
    seed_agent_state(manager, f"agent-{uuid4().hex}", name="Other-Account-Chat", labels={"account": "acct-other"})
    # A room wears the account label too (the workspace's create defaults stamp it onto every create),
    # but it runs on no account, so a sign-in never bounces it.
    seed_agent_state(
        manager, f"agent-{uuid4().hex}", name="Room-Chat", harness=HarnessType.ROOM, labels={"account": account}
    )
    try:
        assert manager.restart_agents_on_account(account) == 3
        assert sorted(argv_log.read_text().splitlines()) == [
            "start Running-Chat --restart --no-resume",
            "start Unobserved-Chat --restart --no-resume",
            "start Waiting-Chat --restart --no-resume",
        ]
    finally:
        manager.stop()


def _typed_turn(text: str, display: str | None = None, at: str | None = None) -> dict[str, Any]:
    return {
        "type": "user_message",
        "event_id": f"turn-{uuid4().hex}",
        "content": text,
        **({"display": display} if display is not None else {}),
        **({"timestamp": at} if at is not None else {}),
    }


def _agent_reply(at: str | None = None, is_auth_error: bool = False) -> dict[str, Any]:
    return {
        "type": "assistant_message",
        "content": "Login expired" if is_auth_error else "Hi",
        "is_auth_error": is_auth_error,
        **({"timestamp": at} if at is not None else {}),
    }


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        pytest.param(
            [_typed_turn("hi"), _agent_reply(), _typed_turn("Who is Aaron?"), _agent_reply(is_auth_error=True)],
            ("Who is Aaron?",),
            id="the-message-the-auth-error-answered",
        ),
        pytest.param(
            [_typed_turn("first"), _typed_turn("second"), _agent_reply(is_auth_error=True), {"type": "special"}],
            ("first", "second"),
            id="every-message-of-the-turn-in-order",
        ),
        pytest.param(
            [
                _typed_turn("hi"),
                _agent_reply(is_auth_error=True),
                _typed_turn("hi again"),
                _agent_reply(is_auth_error=True),
            ],
            ("hi", "hi again"),
            id="every-refused-turn-since-the-last-answer",
        ),
        pytest.param(
            [
                _typed_turn("hi"),
                _agent_reply(is_auth_error=True),
                _typed_turn("hello?"),
                _typed_turn("hi"),
                _agent_reply(is_auth_error=True),
            ],
            ("hi", "hello?"),
            id="a-message-typed-again-once",
        ),
        pytest.param(
            [
                _typed_turn("hi"),
                _agent_reply(),
                _agent_reply(is_auth_error=True, at="2026-10-28T00:39:55.644Z"),
                _typed_turn("what is 2+2?", at="2026-10-28T00:39:55.530Z"),
            ],
            ("what is 2+2?",),
            id="the-error-written-ahead-of-the-message-it-refused",
        ),
        pytest.param(
            [
                _typed_turn("hi", at="2026-10-28T00:39:55.530Z"),
                _agent_reply(is_auth_error=True, at="2026-10-28T00:39:55.644Z"),
                _typed_turn("again", at="2026-10-28T00:41:00.000Z"),
            ],
            (),
            id="a-message-sent-after-the-error",
        ),
        pytest.param(
            [_typed_turn("hi"), _agent_reply(is_auth_error=True), _agent_reply(is_auth_error=True)],
            ("hi",),
            id="a-repeated-auth-error",
        ),
        pytest.param(
            [_typed_turn("hi"), _typed_turn("nudge", display="chip"), _agent_reply(is_auth_error=True)],
            ("hi",),
            id="not-a-machine-line",
        ),
        pytest.param([_typed_turn("hi"), _agent_reply()], (), id="a-reply-that-is-not-an-auth-error"),
        pytest.param(
            [_typed_turn("hi"), _agent_reply(is_auth_error=True), _typed_turn("again")], (), id="the-user-spoke-since"
        ),
        pytest.param(
            [_typed_turn("do it"), _agent_reply(), {"type": "tool_result"}, _agent_reply(is_auth_error=True)],
            (),
            id="a-turn-the-agent-had-worked-on",
        ),
        pytest.param([], (), id="an-empty-transcript"),
    ],
)
def test_the_turns_refused_for_sign_in_are_the_unanswered_ones_an_auth_error_refused(
    events: list[dict[str, Any]], expected: tuple[str, ...]
) -> None:
    assert user_turns_refused_for_sign_in(events) == expected


class _FixedTranscriptReader(ListTranscriptReader):
    """A transcript of the given events, as they are."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        super().__init__([])
        self._events = events


class _ResendTranscripts:
    """Each agent's transcript as a resend reads it, one reader per agent; a message delivered with ``land``
    shows up in it, as a real send's turn does."""

    def __init__(self, events_of: Callable[[str], list[dict[str, Any]]]) -> None:
        self._events_of = events_of
        self._reader_by_agent: dict[str, _FixedTranscriptReader] = {}
        self.read_agent_ids: list[str] = []

    def reader(self, agent_info: AgentInfo) -> TranscriptReader:
        self.read_agent_ids.append(agent_info.id)
        return self._reader_by_agent.setdefault(agent_info.id, _FixedTranscriptReader(self._events_of(agent_info.id)))

    def land(self, agent_info: AgentInfo, text: str) -> SendOutcome:
        self._reader_by_agent[agent_info.id]._events.append(_typed_turn(text))
        return SendOutcome.OK


def _install_resend_capabilities(
    manager: AgentManager,
    ensure_watcher: Callable[[AgentInfo], TranscriptReader],
    deliver: Callable[[AgentInfo, str, str], SendOutcome],
) -> None:
    """Give the manager what a re-auth resend uses: the agent's transcript and the message route's delivery."""
    manager.set_handoff_capabilities(
        HandoffCapabilities(ensure_watcher=ensure_watcher, drain_to_composer=lambda agent_info: "", deliver=deliver)
    )


def test_a_sign_in_resends_the_message_its_failure_refused_once_the_agent_is_back(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    account = f"acct-{uuid4().hex}"
    refused_id, answered_id = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    seed_agent_state(manager, refused_id, name="Refused-Chat", labels={"account": account})
    seed_agent_state(manager, answered_id, name="Answered-Chat", labels={"account": account})
    transcripts = {
        refused_id: [
            _typed_turn("hi"),
            _agent_reply(),
            _typed_turn("Who is Aaron?"),
            _agent_reply(is_auth_error=True),
        ],
        answered_id: [_typed_turn("hi"), _agent_reply()],
    }
    # Each send, and whether the agent's restart had run by then.
    delivered: list[tuple[str, str, bool]] = []

    landing = _ResendTranscripts(lambda agent_id: transcripts[agent_id])

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        is_restarted = f"start {agent_info.name} --restart --no-resume" in argv_log.read_text().splitlines()
        delivered.append((agent_info.id, text, is_restarted))
        return landing.land(agent_info, text)

    _install_resend_capabilities(manager, landing.reader, deliver)
    try:
        assert manager.restart_agents_on_account(account) == 2
        wait_for(
            lambda: not is_chat_resending_after_sign_in(manager, refused_id),
            timeout=10.0,
            error_message="the refused message's resend never settled",
        )
    finally:
        manager.stop()
    assert delivered == [(refused_id, "Who is Aaron?", True)]


def test_every_chat_on_a_signed_in_account_reports_its_resend_until_it_settles(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log, gate = write_gated_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    refused_id, answered_id = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    seed_agent_state(manager, refused_id, name="Refused-Chat", labels={"account": "acct-1"})
    seed_agent_state(manager, answered_id, name="Answered-Chat", labels={"account": "acct-1"})
    transcripts = {
        refused_id: [_typed_turn("hi"), _agent_reply(is_auth_error=True)],
        answered_id: [_typed_turn("hi"), _agent_reply()],
    }
    landing = _ResendTranscripts(lambda agent_id: transcripts[agent_id])
    delivered: list[str] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        delivered.append(agent_info.id)
        return landing.land(agent_info, text)

    _install_resend_capabilities(manager, landing.reader, deliver)
    try:
        manager.restart_agents_on_account_in_background("acct-1")
        # From the moment the sign-in lands, before any restart has finished.
        assert is_chat_resending_after_sign_in(manager, refused_id)
        assert is_chat_resending_after_sign_in(manager, answered_id)
        gate.touch()
        wait_for(
            lambda: not any(is_chat_resending_after_sign_in(manager, agent_id) for agent_id in transcripts),
            timeout=10.0,
            error_message="a chat kept reporting its resend after it settled",
        )
    finally:
        manager.stop()
    assert delivered == [refused_id]


def test_a_restart_that_fails_after_a_sign_in_ends_its_resend(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    failing_mngr = tmp_path / "mngr"
    failing_mngr.write_text("#!/bin/sh\necho 'no such agent' >&2\nexit 1\n")
    failing_mngr.chmod(0o755)
    manager = AgentManager.build(broadcaster, mngr_binary=str(failing_mngr))
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Unrestartable-Chat", labels={"account": "acct-1"})
    try:
        assert manager.restart_agents_on_account("acct-1") == 0
        assert not is_chat_resending_after_sign_in(manager, agent_id)
    finally:
        manager.stop()


def test_a_restart_that_cannot_run_after_a_sign_in_ends_every_resend(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager = AgentManager.build(broadcaster, mngr_binary=str(tmp_path / "no-such-mngr"))
    agent_ids = [f"agent-{uuid4().hex}" for _ in range(2)]
    for index, agent_id in enumerate(agent_ids):
        seed_agent_state(manager, agent_id, name=f"Unstartable-Chat-{index}", labels={"account": "acct-1"})
    try:
        with pytest.raises(ProcessSetupError):
            manager.restart_agents_on_account("acct-1")
        assert not any(is_chat_resending_after_sign_in(manager, agent_id) for agent_id in agent_ids)
    finally:
        manager.stop()


def test_a_sign_in_whose_restart_thread_cannot_start_ends_every_resend(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    agent_ids = [f"agent-{uuid4().hex}" for _ in range(2)]
    for index, agent_id in enumerate(agent_ids):
        seed_agent_state(manager, agent_id, name=f"Shutting-Down-Chat-{index}", labels={"account": "acct-1"})
    # A stopped manager's thread group takes no new threads, as when a sign-in lands during shutdown.
    manager.stop()
    with pytest.raises(ConcurrencyGroupError):
        manager.restart_agents_on_account_in_background("acct-1")
    assert not any(is_chat_resending_after_sign_in(manager, agent_id) for agent_id in agent_ids)


def test_a_chat_reports_its_resend_until_the_later_of_two_overlapping_sign_ins_settles(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Twice-Signed-In-Chat", labels={"account": "acct-1"})
    try:
        manager._begin_resends_after_sign_in("acct-1")
        manager._begin_resends_after_sign_in("acct-1")
        manager._end_resend_after_sign_in(agent_id)
        assert is_chat_resending_after_sign_in(manager, agent_id)
        manager._end_resend_after_sign_in(agent_id)
        assert not is_chat_resending_after_sign_in(manager, agent_id)
    finally:
        manager.stop()


def test_overlapping_sign_ins_resend_a_refused_message_once(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Twice-Signed-In-Chat", labels={"account": "acct-1"})
    landing = _ResendTranscripts(lambda _agent_id: [_typed_turn("hi"), _agent_reply(is_auth_error=True)])
    delivered: list[str] = []
    second_resend = threading.Thread(target=manager._resend_turn_refused_for_sign_in, args=(agent_id,))

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        delivered.append(text)
        if len(delivered) == 1:
            # The second sign-in's resend starts while the first is still delivering, and waits for it.
            second_resend.start()
            second_resend.join(timeout=0.5)
            assert second_resend.is_alive()
        return landing.land(agent_info, text)

    _install_resend_capabilities(manager, landing.reader, deliver)
    try:
        manager._begin_resends_after_sign_in("acct-1")
        manager._begin_resends_after_sign_in("acct-1")
        manager._resend_turn_refused_for_sign_in(agent_id)
        second_resend.join(timeout=10.0)
        assert not second_resend.is_alive()
        assert not is_chat_resending_after_sign_in(manager, agent_id)
    finally:
        manager.stop()
    assert delivered == ["hi"]


def test_a_resend_the_agent_refuses_does_not_fail_the_restarts(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    account = f"acct-{uuid4().hex}"
    for name in ("First-Chat", "Second-Chat"):
        seed_agent_state(manager, f"agent-{uuid4().hex}", name=name, labels={"account": account})
    attempted: list[str] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        attempted.append(agent_info.name)
        raise SendFailedError("the agent is in shell mode", "blocked_input")

    _install_resend_capabilities(
        manager,
        lambda agent_info: _FixedTranscriptReader([_typed_turn("hi"), _agent_reply(is_auth_error=True)]),
        deliver,
    )
    try:
        assert manager.restart_agents_on_account(account) == 2
        wait_for(lambda: len(attempted) == 2, timeout=10.0, error_message="a refused message was never resent")
        assert sorted(attempted) == ["First-Chat", "Second-Chat"]
    finally:
        manager.stop()


@pytest.mark.parametrize(
    ("outcome", "expected_attempts"),
    [
        pytest.param(SendOutcome.OK, ["first", "second"], id="each-lands-in-order"),
        pytest.param(SendOutcome.RESENT, ["first", "second"], id="each-lands-sent-again-by-the-chat-app"),
        pytest.param(SendOutcome.WITHDRAWN, ["first"], id="stop-took-it-back"),
        pytest.param(SendOutcome.NOT_READY, ["first"], id="not-ready"),
        pytest.param(SendOutcome.FAILED, ["first"], id="failed"),
    ],
)
def test_a_resend_sends_each_refused_message_until_one_does_not_land(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, outcome: SendOutcome, expected_attempts: list[str]
) -> None:
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    account = f"acct-{uuid4().hex}"
    seed_agent_state(manager, f"agent-{uuid4().hex}", name="Resent-Chat", labels={"account": account})
    attempted: list[str] = []
    landing = _ResendTranscripts(
        lambda agent_id: [_typed_turn("first"), _typed_turn("second"), _agent_reply(is_auth_error=True)]
    )

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        attempted.append(text)
        if not outcome.is_delivered:
            return outcome
        landing.land(agent_info, text)
        return outcome

    _install_resend_capabilities(manager, landing.reader, deliver)
    try:
        assert manager.restart_agents_on_account(account) == 1
        wait_for(
            lambda: len(attempted) >= len(expected_attempts),
            timeout=10.0,
            error_message="the refused messages were never resent",
        )
    finally:
        manager.stop()
    assert attempted == expected_attempts


def test_a_sign_in_resends_nothing_to_a_chat_that_is_switching(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, [])
    _converging_chat(manager, store, phase=HandoffPhase.FAILED, is_retiring_archived=False)
    # A chat on the same account that is not switching, so the run shows the resend does happen.
    settled_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, settled_id, name="Settled-Chat", labels={"account": "acct-anthropic"})
    attempted: list[tuple[str, str]] = []
    landing = _ResendTranscripts(lambda agent_id: [_typed_turn("hi"), _agent_reply(is_auth_error=True)])

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        attempted.append((agent_info.id, text))
        return landing.land(agent_info, text)

    _install_resend_capabilities(manager, landing.reader, deliver)
    try:
        assert manager.restart_agents_on_account("acct-anthropic") == 2
    finally:
        manager.stop()
    assert "start Chat-1 --restart --no-resume" in argv_log.read_text().splitlines()
    assert (set(landing.read_agent_ids), attempted) == ({settled_id}, [(settled_id, "hi")])


def test_a_resent_turn_lands_when_a_turn_with_its_text_is_new_even_once_the_original_left_the_tail() -> None:
    original = _typed_turn("second")
    seen = _ids_of_user_turns_saying([_typed_turn("first"), original, _agent_reply(is_auth_error=True)], "second")

    assert not _has_new_user_turn_saying([original, _agent_reply()], "second", seen)
    assert _has_new_user_turn_saying([_agent_reply(), _typed_turn("second\n")], "second", seen)


def _set_queued_messages(manager: AgentManager, agent_id: str, *contents: str) -> None:
    with manager._lock:
        agent = manager._agents[agent_id]
        queued = tuple(
            QueuedMessageState(queued_id=f"q{index}", content=content, timestamp="t")
            for index, content in enumerate(contents)
        )
        manager._agents[agent_id] = agent.model_copy_update(to_update(agent.field_ref().queued_messages, queued))


def test_a_resend_waits_for_its_message_while_the_agent_holds_it_in_its_queue(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager = AgentManager.build(broadcaster)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Busy-Chat")
    agent_info = manager.get_agent_info_by_id(agent_id)
    assert agent_info is not None
    refused_second = _typed_turn("second")
    reader = _FixedTranscriptReader([_typed_turn("first"), refused_second, _agent_reply(is_auth_error=True)])
    _set_queued_messages(manager, agent_id, "second")
    seen = frozenset({refused_second["event_id"]})
    wait = threading.Thread(target=manager._wait_for_resent_turn, args=(agent_info, reader, "second", seen, 0.1))
    try:
        wait.start()
        # Well past its landing timeout, and still waiting, since the agent has the message queued.
        wait.join(timeout=0.6)
        assert wait.is_alive()
        _set_queued_messages(manager, agent_id)
        reader._events.append(_typed_turn("second"))
        wait.join(timeout=5.0)
        assert not wait.is_alive()
        # Neither queued nor landed: the wait ends at its timeout.
        started = time.monotonic()
        manager._wait_for_resent_turn(agent_info, reader, "never sent", frozenset(), timeout_seconds=0.1)
        assert time.monotonic() - started < 5.0
    finally:
        manager.stop()
        wait.join(timeout=5.0)


def test_a_sign_in_resends_nothing_to_an_agent_its_chat_moved_on_from_during_the_restart(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log, gate = write_gated_mngr_binary(tmp_path)
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(broadcaster, chat_record_store=store, mngr_binary=mngr_binary)
    first, second = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"account": "acct-1"})
    # Restarted after Chat-1, so once its resend runs, Chat-1's has been started too.
    settled_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, settled_id, name="Settled-Chat", labels={"account": "acct-1"})
    attempted: list[str] = []
    landing = _ResendTranscripts(lambda agent_id: [_typed_turn("hi"), _agent_reply(is_auth_error=True)])

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        attempted.append(agent_info.id)
        return landing.land(agent_info, text)

    _install_resend_capabilities(manager, landing.reader, deliver)
    try:
        manager.restart_agents_on_account_in_background("acct-1")
        wait_for(lambda: argv_log.exists() and argv_log.read_text() != "", error_message="the restart never ran")
        # The chat finishes moving to another agent while the restart is still running.
        seed_agent_state(manager, second, name="Chat-1-next", labels={"account": "acct-2", "chat_id": first})
        store.write(make_two_member_chat_record(first, second))
        manager.refresh_chat_records()
        gate.touch()
        wait_for(lambda: settled_id in attempted, error_message="the settled chat's message was never resent")
    finally:
        manager.stop()
    assert argv_log.read_text().splitlines()[0] == "start Chat-1 --restart --no-resume"
    assert (set(landing.read_agent_ids), attempted) == ({settled_id}, [settled_id])


class _StopDuringSendMngrMessenger(RecordingMngrMessenger):
    """A recording messenger that runs each of ``during_send`` while a send is in flight."""

    during_send: list[Callable[[], None]] = []

    def send_to_agent(
        self,
        agent_id: MngrAgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        for run in self.during_send:
            run()
        return super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)


class _LostSendChat:
    """One claude chat whose transcript shows only the turns a test lands in it, and the messages sent to it
    again after its process ended. ``is_resend_routed`` sends each resend through the chat's session, as the
    message route does, so a resend is itself kept for sending again."""

    def __init__(
        self,
        broadcaster: WebSocketBroadcaster,
        *,
        is_resend_routed: bool = False,
        messenger: RecordingMngrMessenger | None = None,
    ) -> None:
        self.agent_id = f"agent-{uuid4().hex}"
        self.manager = AgentManager.build(
            broadcaster, messenger=messenger if messenger is not None else RecordingMngrMessenger()
        )
        self.transcript = _FixedTranscriptReader([])
        self.resent: list[str] = []
        self._is_resend_routed = is_resend_routed
        _install_resend_capabilities(self.manager, lambda agent_info: self.transcript, self._deliver)
        self.observe(AgentLifecycleState.RUNNING)

    def observe(self, state: AgentLifecycleState) -> None:
        details = _agent_details("Lost-Send-Chat", agent_id=MngrAgentId(self.agent_id), state=state)
        self.manager._handle_observe_event(make_agent_state_event(details))

    def send(self, text: str) -> None:
        agent_info = self.manager.get_agent_info_by_id(self.agent_id)
        assert agent_info is not None
        assert self.manager.get_or_create_session(agent_info).send(text, uuid4().hex) is SendOutcome.OK

    def _deliver(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        self.resent.append(text)
        if self._is_resend_routed:
            return self.manager.get_or_create_session(agent_info).send(text, message_id)
        return SendOutcome.OK


def test_a_message_lost_with_its_agents_process_is_sent_again(broadcaster: WebSocketBroadcaster) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.send("what is 5+5?")
        chat.observe(AgentLifecycleState.DONE)
        wait_for(lambda: chat.resent == ["what is 5+5?"], error_message="the lost message was never sent again")
    finally:
        chat.manager.stop()


def test_a_message_the_transcript_holds_is_not_sent_again_when_the_process_exits(
    broadcaster: WebSocketBroadcaster,
) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.send("what is 5+5?")
        chat.transcript._events.append(_typed_turn("what is 5+5?", at=_recorded_at(time.time())))
        chat.send("and 6+6?")
        chat.transcript._events.append(_typed_turn("and 6+6?", at=_recorded_at(time.time())))
        chat.observe(AgentLifecycleState.DONE)
    finally:
        chat.manager.stop()
    assert chat.resent == []


def test_a_message_the_chat_app_sends_outside_a_session_is_kept_for_sending_again(
    broadcaster: WebSocketBroadcaster,
) -> None:
    """The flush route's queue block goes to a just-restarted agent outside its session, and is kept the same."""
    chat = _LostSendChat(broadcaster)
    try:
        assert (
            chat.manager.send_message_kept_until_recorded(chat.agent_id, HarnessType.CLAUDE, "queued block")
            is SendDelivery.DELIVERED
        )
        chat.observe(AgentLifecycleState.DONE)
        wait_for(lambda: chat.resent == ["queued block"], error_message="the lost block was never sent again")
    finally:
        chat.manager.stop()


@pytest.mark.parametrize(
    ("sent", "recorded", "display"),
    [
        pytest.param("/model opus", "/model opus", DisplayKind.HIDDEN, id="a-machine-line"),
        pytest.param("!ls -la", "<bash-input>ls -la</bash-input>", DisplayKind.PERSON_CHIP, id="a-bash-mode-command"),
    ],
)
def test_a_send_the_transcript_holds_as_a_machine_line_is_not_sent_again_when_the_process_exits(
    broadcaster: WebSocketBroadcaster, sent: str, recorded: str, display: DisplayKind
) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.send(sent)
        chat.transcript._events.append(_typed_turn(recorded, display=display.value, at=_recorded_at(time.time())))
        chat.observe(AgentLifecycleState.DONE)
    finally:
        chat.manager.stop()
    assert chat.resent == []


def test_an_earlier_turn_saying_the_same_does_not_count_as_the_lost_message(
    broadcaster: WebSocketBroadcaster,
) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.transcript._events.append(_typed_turn("yes", at="2026-01-01T00:00:00.000Z"))
        chat.send("yes")
        chat.observe(AgentLifecycleState.DONE)
        wait_for(lambda: chat.resent == ["yes"], error_message="the lost message was never sent again")
    finally:
        chat.manager.stop()


def _kept_send(text: str, sent_after: float) -> _UnrecordedSend:
    return _UnrecordedSend(text=text, sent_after=sent_after, sent_at=0.0, is_resend=False)


def _recorded_at(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, timezone.utc).isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize(
    ("events", "lost_texts"),
    [
        pytest.param([], ["first", "second"], id="nothing-recorded"),
        pytest.param([_typed_turn("first", at=_recorded_at(50.0))], ["first", "second"], id="recorded-before-both"),
        pytest.param([_typed_turn("first", at=_recorded_at(150.0))], ["second"], id="recorded-between-them"),
        pytest.param(
            [_typed_turn("first\nsecond", at=_recorded_at(250.0))], [], id="recorded-after-both-in-other-words"
        ),
        pytest.param([_typed_turn("first")], [], id="a-message-it-cannot-place"),
        pytest.param([_agent_reply(at=_recorded_at(250.0))], ["first", "second"], id="only-a-reply"),
    ],
)
def test_the_sends_a_transcript_does_not_hold_are_those_after_its_last_user_message(
    events: list[dict[str, Any]], lost_texts: list[str]
) -> None:
    sends = [_kept_send("first", 100.0), _kept_send("second", 200.0)]
    assert [send.text for send in _sends_the_transcript_does_not_hold(events, sends)] == lost_texts


def test_a_stopped_agent_is_not_sent_its_unrecorded_messages_again(broadcaster: WebSocketBroadcaster) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.send("what is 5+5?")
        chat.observe(AgentLifecycleState.STOPPED)
        chat.observe(AgentLifecycleState.RUNNING)
        chat.observe(AgentLifecycleState.DONE)
    finally:
        chat.manager.stop()
    assert chat.resent == []


def test_messages_delivered_before_or_during_a_stop_are_not_sent_again(broadcaster: WebSocketBroadcaster) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.send("what is 5+5?")
        with chat.manager.letting_go_of_unrecorded_sends(chat.agent_id):
            chat.send("and 6+6?")
            chat.observe(AgentLifecycleState.DONE)
        chat.observe(AgentLifecycleState.RUNNING)
        chat.observe(AgentLifecycleState.DONE)
    finally:
        chat.manager.stop()
    assert chat.resent == []


def test_a_send_a_stop_began_and_ended_during_is_not_kept_for_sending_again(broadcaster: WebSocketBroadcaster) -> None:
    """Stop handed the message back while it was in flight, so its landing afterwards does not bring it back."""
    messenger = _StopDuringSendMngrMessenger()
    chat = _LostSendChat(broadcaster, messenger=messenger)

    def stop_the_agent() -> None:
        with chat.manager.letting_go_of_unrecorded_sends(chat.agent_id):
            pass

    messenger.during_send.append(stop_the_agent)
    try:
        chat.send("what is 5+5?")
    finally:
        chat.manager.stop()
    assert chat.agent_id not in chat.manager._unrecorded_sends_by_agent


def test_a_stop_takes_back_the_sends_in_flight_when_it_began_and_no_later_one() -> None:
    messenger = RecordingMngrMessenger()
    manager = AgentManager.build(WebSocketBroadcaster(), messenger=messenger)
    agent_id = MngrAgentId()
    manager.send_message_to_agent(agent_id, "before the stop")
    with manager.letting_go_of_unrecorded_sends(str(agent_id)):
        manager.send_message_to_agent(agent_id, "during the stop")
    manager.send_message_to_agent(agent_id, "after the stop")
    assert [is_taken_back() for is_taken_back in messenger.taken_back_checks] == [True, False, False]


def test_stopping_a_chat_lets_go_of_the_sends_kept_for_resending(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Stopped-Chat")
    manager._keep_unrecorded_send(agent_id, "what is 5+5?", time.time(), stops_begun_before_send=0)
    try:
        manager.stop_chat(ChatId(agent_id))
    finally:
        manager.stop()
    assert argv_log.read_text().splitlines() == ["stop Stopped-Chat"]
    assert agent_id not in manager._unrecorded_sends_by_agent


def test_an_agent_the_stream_reports_removed_takes_its_kept_sends_with_it(broadcaster: WebSocketBroadcaster) -> None:
    chat = _LostSendChat(broadcaster)
    try:
        chat.send("what is 5+5?")
        details = _agent_details("Lost-Send-Chat", agent_id=MngrAgentId(chat.agent_id))
        chat.manager._handle_observe_event(make_agent_removed_event(details.id, details.name, details.host.id))
    finally:
        chat.manager.stop()
    assert chat.agent_id not in chat.manager._unrecorded_sends_by_agent


def test_a_message_kept_too_long_is_not_sent_again(broadcaster: WebSocketBroadcaster) -> None:
    chat = _LostSendChat(broadcaster)
    now = time.monotonic()
    chat.manager._unrecorded_sends_by_agent[chat.agent_id] = [
        _UnrecordedSend(
            text="old", sent_after=time.time(), sent_at=now - _UNRECORDED_SEND_KEPT_SECONDS - 1.0, is_resend=False
        ),
        _UnrecordedSend(text="new", sent_after=time.time(), sent_at=now, is_resend=False),
    ]
    try:
        chat.observe(AgentLifecycleState.DONE)
        wait_for(lambda: len(chat.resent) > 0, error_message="the fresh message was never sent again")
    finally:
        chat.manager.stop()
    assert chat.resent == ["new"]


def test_a_failed_resend_leaves_the_messages_after_it(broadcaster: WebSocketBroadcaster) -> None:
    """They would land ahead of the one that failed, or fail the same way."""
    chat = _LostSendChat(broadcaster)
    tried: list[str] = []

    def refuse(_agent_info: AgentInfo, text: str, _message_id: str) -> SendOutcome:
        tried.append(text)
        raise SendFailedError("the agent would not start")

    _install_resend_capabilities(chat.manager, lambda _agent_info: chat.transcript, refuse)
    try:
        chat.manager._resend_sends_lost_with_process(
            chat.agent_id, (_kept_send("first", 0.0), _kept_send("second", 0.0))
        )
    finally:
        chat.manager.stop()
    assert tried == ["first"]


def test_nothing_lost_is_sent_to_a_chat_that_is_switching(broadcaster: WebSocketBroadcaster) -> None:
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(broadcaster, messenger=RecordingMngrMessenger(), chat_record_store=store)
    agent_id, _successor = _converging_chat(manager, store, phase=HandoffPhase.SUMMARIZING, is_retiring_archived=False)
    resent: list[str] = []

    def record(_agent_info: AgentInfo, text: str, _message_id: str) -> SendOutcome:
        resent.append(text)
        return SendOutcome.OK

    _install_resend_capabilities(manager, lambda _agent_info: _FixedTranscriptReader([]), record)
    try:
        assert manager.get_agent_info_by_id(agent_id) is not None
        manager._resend_sends_lost_with_process(agent_id, (_kept_send("what is 5+5?", 0.0),))
    finally:
        manager.stop()
    assert resent == []


def test_a_message_lost_twice_is_not_sent_a_third_time(broadcaster: WebSocketBroadcaster) -> None:
    chat = _LostSendChat(broadcaster, is_resend_routed=True)
    try:
        chat.send("what is 5+5?")
        chat.observe(AgentLifecycleState.DONE)
        wait_for(lambda: chat.resent == ["what is 5+5?"], error_message="the lost message was never sent again")
        chat.observe(AgentLifecycleState.RUNNING)
        chat.observe(AgentLifecycleState.DONE)
    finally:
        chat.manager.stop()
    assert chat.resent == ["what is 5+5?"]


def test_the_verbs_of_a_recorded_chat_act_on_the_right_agents(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, first, second = _recorded_chat(broadcaster, mngr_binary, archived_state="WAITING")
    try:
        manager.rename_chat(first, "New Name")
        with manager._lock:
            manager._pending_permission_ids_by_agent[second] = {"req-1"}
        assert manager.has_pending_permission(ChatId(first))
        assert not manager.has_pending_permission(ChatId(second))
        # A sign-in restarts the chat's active agent and never its archived member, though
        # both carry an ``account`` label and both are live.
        assert manager.restart_agents_on_account("acct-1") == 0
        assert manager.restart_agents_on_account("acct-2") == 1
        manager.stop_chat(ChatId(first))

        manager.destroy_chat(ChatId(first))

        argv_lines = argv_log.read_text().splitlines()
        # The rename is reflected in the tracked name at once, so the restart and the stop name the new one.
        assert argv_lines == [
            f"rename {second} New-Name --label display_name=New Name",
            "start New-Name --restart --no-resume",
            "stop New-Name",
            f"destroy {first} {second} --force",
        ]
        assert store.read(ChatId(first)) is None
        assert manager.get_agent_by_id(first) is None and manager.get_agent_by_id(second) is None
        assert manager.get_chat_snapshots() == []
    finally:
        manager.stop()


def test_stopping_or_destroying_a_recorded_chat_with_no_active_agent_is_refused(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store, first, second = _recorded_chat(broadcaster, mngr_binary)
    try:
        manager.remove_agent(second)
        with pytest.raises(AgentStopError):
            manager.stop_chat(ChatId(first))
        with pytest.raises(AgentDestroyError):
            manager.destroy_chat(ChatId(first))
        assert not argv_log.exists()
    finally:
        manager.stop()


def test_a_record_that_cannot_be_removed_fails_the_destroy_as_a_destroy_error(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The agents are gone but the record would resurrect the chat at the next build, so the verb
    reports the failure through the error its callers handle, not a foreign one."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store, first, second = _recorded_chat(broadcaster, mngr_binary, store=_UnremovableChatRecordStore())
    try:
        with pytest.raises(AgentDestroyError, match="folder could not be removed"):
            manager.destroy_chat(ChatId(first))
        assert argv_log.read_text().splitlines() == [f"destroy {first} {second} --force"]
    finally:
        manager.stop()


def test_destroying_or_discarding_a_chat_with_no_record_removes_its_folder(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A chat's fast mode lives in its folder, so a chat that never had a record still has one to remove."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    chats_root = tmp_path / "chats"
    manager = AgentManager.build(
        broadcaster,
        mngr_binary=mngr_binary,
        chat_record_store=FileChatRecordStore(root=chats_root),
        chat_files_root=chats_root,
    )
    try:
        seed_agent_state(manager, "agent-plain", name="Chat-1")
        manager.set_fast_mode_state(ChatId("agent-plain"), ChatFastModeState(mode=FastModeMode.ON))
        manager.destroy_chat(ChatId("agent-plain"))
        assert not (chats_root / "agent-plain").exists()

        seed_failed_chat(manager, ChatId("failed-1"), "Chat 2")
        manager.set_fast_mode_state(ChatId("failed-1"), ChatFastModeState(mode=FastModeMode.ON))
        assert manager.discard_provisional_chat("failed-1") is True
        assert not (chats_root / "failed-1").exists()
    finally:
        manager.stop()


def test_deleting_a_chat_whose_first_agent_mngr_no_longer_lists_destroys_every_agent_that_is_left(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """mngr destroys nothing when one name of a destroy matches no agent, so the destroy names only the members
    mngr still lists; the chat is forgotten as a whole, its first agent's id included."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    chats_root = tmp_path / "chats"
    store = FileChatRecordStore(root=chats_root)
    stamps = MessageStampStore(path=None)
    manager = AgentManager.build(
        broadcaster,
        mngr_binary=mngr_binary,
        chat_record_store=store,
        chat_files_root=chats_root,
        message_stamps=stamps,
    )
    first, second, third = (f"agent-{uuid4().hex}" for _ in range(3))
    try:
        seed_agent_state(manager, second, name=f"archived-2-Chat-1-{second}", state="STOPPED")
        seed_agent_state(manager, third, name="Chat-1", harness=HarnessType.CODEX)
        store.write(
            ChatRecord(
                chat_id=ChatId(first),
                agents=(
                    make_chat_agent_entry(1, first, is_archived=True),
                    make_chat_agent_entry(2, second, is_archived=True),
                    make_chat_agent_entry(3, third, is_archived=False, harness=HarnessType.CODEX),
                ),
            )
        )
        manager.refresh_chat_records()
        stamps.record(ChatId(first), at=100.0)

        manager.destroy_chat(ChatId(first))

        assert argv_log.read_text().splitlines() == [f"destroy {second} {third} --force"]
        assert store.read(ChatId(first)) is None and not (chats_root / first).exists()
        assert manager.get_agent_by_id(second) is None and manager.get_agent_by_id(third) is None
        assert manager.get_chat_snapshots() == []
        assert stamps.read() == {}
    finally:
        manager.stop()


def test_deleting_a_seeded_chat_names_neither_its_seed_nor_an_agent_mngr_no_longer_lists(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_record_store=store)
    chat, archived, active = (f"agent-{uuid4().hex}" for _ in range(3))
    try:
        seed_agent_state(manager, active, name="Chat-1")
        store.write(
            ChatRecord(
                chat_id=ChatId(chat),
                agents=(
                    make_chat_agent_entry(1, chat, is_archived=True, harness=HarnessType.SEED),
                    make_chat_agent_entry(2, archived, is_archived=True),
                    make_chat_agent_entry(3, active, is_archived=False),
                ),
            )
        )
        manager.refresh_chat_records()

        manager.destroy_chat(ChatId(chat))

        assert argv_log.read_text().splitlines() == [f"destroy {active} --force"]
        assert store.read(ChatId(chat)) is None and manager.get_agent_by_id(active) is None
    finally:
        manager.stop()


def test_an_archived_members_removal_leaves_its_chats_records_and_transcripts_standing(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager, _store, first, second = _recorded_chat(broadcaster)
    evicted: list[str] = []
    manager.set_watcher_eviction_callback(evicted.append)
    try:
        manager.record_presence(ChatId(first), _visible_report())
        manager.remove_agent(first)
        # The chat's per-chat state (its presence, here) belongs to the chat, not the member.
        assert manager._oom_prioritizer._presence.is_open(ChatId(first))
        assert [snapshot.chat_id for snapshot in manager.get_chat_snapshots()] == [first]
        # The member's own resident transcript goes; the chat's active segment stays.
        assert evicted == [first]
    finally:
        manager.stop()


def _resident_recorded_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> tuple[AgentManager, ChatAppState, AgentDetails, AgentDetails, str]:
    """A recorded chat as the observer lists it, its archived segment loaded and its active agent watched.

    Returns the manager, the state holding both resident, the active agent's running and stopped details,
    and the chat id.
    """
    manager, _store, first, second = _recorded_chat(broadcaster)
    state = build_test_state(agent_manager=manager)
    archived = _agent_details(
        f"archived-1-Chat-1-{first}", agent_id=MngrAgentId(first), state=AgentLifecycleState.STOPPED
    )
    active = _agent_details("Chat-1", agent_id=MngrAgentId(second), state=AgentLifecycleState.RUNNING)
    stopped = active.model_copy_update(to_update(active.field_ref().state, AgentLifecycleState.STOPPED))
    manager._handle_observe_event(make_agent_state_event(archived))
    manager._handle_observe_event(make_agent_state_event(active))
    state.get_or_create_loader(make_agent_fixture(tmp_path, agent_id=first)[0])
    state.get_or_create_watcher(make_agent_fixture(tmp_path, agent_id=second)[0])
    assert (set(state.loaders), set(state.watchers)) == ({first}, {second})
    return manager, state, active, stopped, first


def test_a_chat_whose_active_agent_stops_unstreamed_drops_its_archived_segments_too(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, state, _active, stopped, _chat_id = _resident_recorded_chat(broadcaster, tmp_path)
    try:
        manager._handle_observe_event(make_agent_state_event(stopped))

        assert (state.loaders, state.watchers) == ({}, {})
    finally:
        state.shutdown()


@pytest.mark.parametrize("is_removed_by_the_observer", [True, False], ids=["observe-stream", "remove-agent"])
def test_removing_a_chats_active_agent_drops_the_whole_chat_and_ends_its_streams(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, is_removed_by_the_observer: bool
) -> None:
    """A stop while streamed leaves the chat resident, and once the active agent is gone the release can no
    longer tell the chat is stopped, so the removal has to drop the archived segments as well. Nothing feeds
    the chat's open stream after that, so the removal ends it: the page reconnects and resyncs instead of
    reading as connected with nothing arriving."""
    manager, state, active, stopped, chat_id = _resident_recorded_chat(broadcaster, tmp_path)
    try:
        stream = state.event_queues.register(chat_id)
        manager._handle_observe_event(make_agent_state_event(stopped))
        assert (set(state.loaders), set(state.watchers)) == ({chat_id}, {str(active.id)})

        if is_removed_by_the_observer:
            manager._handle_observe_event(make_agent_removed_event(active.id, active.name, active.host.id))
        else:
            manager.remove_agent(str(active.id))

        assert (state.loaders, state.watchers) == ({}, {})
        assert stream.get(timeout=1) is None
        assert not state.event_queues.has_consumers(chat_id)
    finally:
        state.shutdown()


def test_removing_an_archived_member_leaves_its_chats_stream_open(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, state, _active, _stopped, chat_id = _resident_recorded_chat(broadcaster, tmp_path)
    try:
        stream = state.event_queues.register(chat_id)
        archived = _agent_details(
            f"archived-1-Chat-1-{chat_id}", agent_id=MngrAgentId(chat_id), state=AgentLifecycleState.STOPPED
        )

        manager._handle_observe_event(make_agent_removed_event(archived.id, archived.name, archived.host.id))

        assert state.event_queues.has_consumers(chat_id)
        assert stream.empty()
    finally:
        state.shutdown()


def test_letting_go_a_chats_never_reported_active_agent_drops_the_whole_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A created active agent the observe stream never reports is let go, and the release cannot tell an
    untracked active agent's chat is stopped, so the let-go has to drop the archived segments as well."""
    manager, _store, first, second = _recorded_chat(broadcaster)
    state = build_test_state(agent_manager=manager)
    try:
        created = manager.get_agent_by_id(second)
        assert created is not None
        manager._note_agent_created(created)
        state.get_or_create_loader(make_agent_fixture(tmp_path, agent_id=first)[0])
        state.get_or_create_watcher(make_agent_fixture(tmp_path, agent_id=second)[0])
        archived = _agent_details(
            f"archived-1-Chat-1-{first}", agent_id=MngrAgentId(first), state=AgentLifecycleState.STOPPED
        )

        for _ in range(FULL_SNAPSHOTS_BEFORE_A_CREATED_AGENT_IS_LET_GO):
            manager._handle_observe_event(make_full_agent_state_event([archived]))

        assert manager.get_agent_by_id(second) is None
        assert (state.loaders, state.watchers) == ({}, {})
    finally:
        state.shutdown()


def test_an_archived_member_stopping_evicts_only_its_own_transcript(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A retiring agent that is still running when it is archived stops a moment later; that
    death is the member's, not the chat's, so the active agent's watcher (which a user may be
    viewing) stays resident."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store, first, second = _recorded_chat(broadcaster, mngr_binary=mngr_binary)
    evicted: list[str] = []
    manager.set_watcher_eviction_callback(evicted.append)
    try:
        for agent_id, name in ((second, "Chat-1"), (first, f"archived-1-Chat-1-{first}")):
            details = _agent_details(name, agent_id=MngrAgentId(agent_id), state=AgentLifecycleState.RUNNING)
            manager._handle_observe_event(make_agent_state_event(details))
        assert evicted == []

        first_details = _agent_details(f"archived-1-Chat-1-{first}", agent_id=MngrAgentId(first))
        stopped = first_details.model_copy_update(
            to_update(first_details.field_ref().state, AgentLifecycleState.STOPPED)
        )
        manager._handle_observe_event(make_agent_state_event(stopped))
        assert evicted == [first]

        # Edge-triggered: a read of the archived segment rebuilds it, and a later tick must not drop it.
        manager._handle_observe_event(make_agent_state_event(stopped))
        assert evicted == [first]
    finally:
        manager.stop()
    # Reported running after its chat moved on, the member is stopped by the manager too.
    assert _stop_lines(argv_log) == [f"stop archived-1-Chat-1-{first}"]


def _stop_lines(argv_log: Path) -> list[str]:
    return (
        [line for line in argv_log.read_text().splitlines() if line.startswith("stop ")] if argv_log.exists() else []
    )


def test_a_retired_member_reported_running_is_stopped_and_the_active_agent_is_not(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The handoff's stop of the retiring agent never landed (its tracked state read stopped while a restarted
    process ran): when the observe stream reports that member running, the manager stops it."""
    mngr_binary, argv_log, gate = write_gated_mngr_binary(tmp_path)
    manager, _store, first, second = _recorded_chat(broadcaster, mngr_binary=mngr_binary)
    archived_name = f"archived-1-Chat-1-{first}"
    try:
        # Every mngr call waits on the gate, so a stop one of these readings started would still be in flight.
        manager._handle_observe_event(make_agent_state_event(_agent_details("Chat-1", agent_id=MngrAgentId(second))))
        stopped = _agent_details(archived_name, agent_id=MngrAgentId(first), state=AgentLifecycleState.STOPPED)
        manager._handle_observe_event(make_agent_state_event(stopped))
        assert manager._retired_stops_in_flight == set()

        running = stopped.model_copy_update(to_update(stopped.field_ref().state, AgentLifecycleState.RUNNING))
        manager._handle_observe_event(make_agent_state_event(running))
        assert manager._retired_stops_in_flight == {first}
    finally:
        gate.touch()
        manager.stop()
    assert _stop_lines(argv_log) == [f"stop {archived_name}"]


@pytest.mark.parametrize("stop_exit_code", [0, 1], ids=["stop-succeeds", "stop-refused"])
def test_a_retired_member_still_reported_running_after_its_stop_is_stopped_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, stop_exit_code: int
) -> None:
    """A stop that did not take, or that mngr refused, leaves the member's reading unchanged, so the next report of
    it running, with no change of state, tries again."""
    mngr_binary, argv_log, gate = write_gated_mngr_binary(tmp_path, exit_code=stop_exit_code)
    manager, _store, first, second = _recorded_chat(broadcaster, mngr_binary=mngr_binary)
    archived_name = f"archived-1-Chat-1-{first}"
    running = _agent_details(archived_name, agent_id=MngrAgentId(first))
    try:
        manager._handle_observe_event(
            make_full_agent_state_event([_agent_details("Chat-1", agent_id=MngrAgentId(second)), running])
        )
        assert manager._retired_stops_in_flight == {first}
        gate.touch()
        wait_for(lambda: manager._retired_stops_in_flight == set(), timeout=15.0)

        relabeled = running.model_copy_update(
            to_update(running.field_ref().labels, {**running.labels, "display_name": "Chat 1 (archived 1)"})
        )
        manager._handle_observe_event(make_agent_state_event(relabeled))
    finally:
        gate.touch()
        manager.stop()
    assert _stop_lines(argv_log) == [f"stop {archived_name}", f"stop {archived_name}"]


@pytest.mark.parametrize(
    ("state", "is_secondary", "is_stopped"),
    [
        (AgentLifecycleState.WAITING, False, True),
        (AgentLifecycleState.UNKNOWN, False, False),
        (AgentLifecycleState.WAITING, True, False),
    ],
)
def test_the_first_snapshot_stops_a_retired_member_reading_running_from_the_live_chat_alone(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    state: AgentLifecycleState,
    is_secondary: bool,
    is_stopped: bool,
) -> None:
    """A member that reads UNKNOWN could not be observed, which says nothing of it running, so it is left alone; a
    preview leaves the stop to the live chat."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store, first, second = _recorded_chat(broadcaster, mngr_binary=mngr_binary, is_secondary=is_secondary)
    archived_name = f"archived-1-Chat-1-{first}"
    try:
        manager._handle_observe_event(
            make_full_agent_state_event(
                [
                    _agent_details("Chat-1", agent_id=MngrAgentId(second)),
                    _agent_details(archived_name, agent_id=MngrAgentId(first), state=state),
                ]
            )
        )
    finally:
        manager.stop()
    # The stop joins every thread the snapshot started, so nothing else is still on its way.
    assert _stop_lines(argv_log) == ([f"stop {archived_name}"] if is_stopped else [])


def test_removing_an_archived_member_through_the_observe_stream_keeps_the_chat(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager, _store, first, second = _recorded_chat(broadcaster)
    try:
        manager.record_presence(ChatId(first), _visible_report())
        manager._handle_observe_event(make_agent_state_event(_agent_details("Chat-1", agent_id=MngrAgentId(second))))
        first_details = _agent_details(
            f"archived-1-Chat-1-{first}", agent_id=MngrAgentId(first), state=AgentLifecycleState.STOPPED
        )
        manager._handle_observe_event(make_agent_state_event(first_details))
        manager._handle_observe_event(
            make_agent_removed_event(first_details.id, first_details.name, first_details.host.id)
        )
        assert manager._oom_prioritizer._presence.is_open(ChatId(first))
        assert [snapshot.chat_id for snapshot in manager.get_chat_snapshots()] == [first]
    finally:
        manager.stop()


def test_a_recorded_chat_whose_active_agent_is_unknown_lists_nothing(
    broadcaster: WebSocketBroadcaster,
) -> None:
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(broadcaster, chat_record_store=store)
    first, second = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    try:
        seed_agent_state(manager, first, name=f"archived-1-Chat-1-{first}", state="STOPPED")
        store.write(make_two_member_chat_record(first, second))
        manager.refresh_chat_records()
        # The record names the first agent, so it is not a chat of its own either.
        assert manager.get_chat_snapshots() == []
        assert manager.get_chat_snapshot(first) is None
        assert manager.get_chat_ids() == []
        assert manager.current_agent_id_of_chat(ChatId(first)) is None
    finally:
        manager.stop()


# The handoff: moving a chat to another harness (``chat_handoffs.py`` runs it; these cover the manager's side).


class _TranscriptWithUserTurn(ListTranscriptReader):
    """Three events, the second a user turn the user typed, so a handoff off this agent is not a fresh start."""

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        events = super().get_all_events(session_id)
        return [
            events[0],
            {**events[1], "type": "user_message", "timestamp": "2026-09-13T11:00:00+00:00"},
            events[2],
        ]


def _handoff_capabilities(
    sent: list[tuple[str, str, str]], is_summary_written: bool = True, has_user_turn: bool = True
) -> HandoffCapabilities:
    """Capabilities whose send records itself and, for the summary request, writes the file at once. The
    retiring agent's transcript carries a user turn unless ``has_user_turn`` is off, which makes every
    handoff a fresh start."""

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        sent.append((agent_info.id, text, message_id))
        if is_summary_written:
            write_summary_for_request(text)
        return SendOutcome.OK

    event_ids = ["e-1", "e-2", "e-3"]
    return HandoffCapabilities(
        ensure_watcher=lambda agent_info: (
            _TranscriptWithUserTurn(event_ids) if has_user_turn else ListTranscriptReader(event_ids)
        ),
        drain_to_composer=lambda agent_info: "queued text",
        deliver=deliver,
    )


def _openai_account() -> str:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "openai", "OpenAI")
    return account_id


def _handoff_manager(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    sent: list[tuple[str, str, str]],
    has_user_turn: bool = True,
    messenger: RecordingMngrMessenger | None = None,
) -> tuple[AgentManager, InMemoryChatRecordStore, Path]:
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(
        broadcaster,
        chat_record_store=store,
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
        prompt_template_path=CONTINUE_CHAT_TEMPLATE_PATH,
        messenger=messenger if messenger is not None else RecordingMngrMessenger(),
    )
    manager.set_handoff_capabilities(_handoff_capabilities(sent, has_user_turn=has_user_turn))
    return manager, store, argv_log


def _wait_until_settled(store: ChatRecordStore, chat_id: ChatId) -> ChatRecord:
    wait_for(lambda: (record := store.read(chat_id)) is not None and record.handoff is None, timeout=15.0)
    record = store.read(chat_id)
    assert record is not None
    return record


def test_a_handoff_moves_a_chat_to_a_new_agent_on_another_harness(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    account = _openai_account()
    try:
        phase, block = manager.begin_handoff(ChatId(first), account, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        assert (phase, block) == (HandoffPhase.SUMMARIZING, "queued text")

        record = _wait_until_settled(store, ChatId(first))
        assert [entry.harness for entry in record.agents] == [HarnessType.CLAUDE, HarnessType.CODEX]
        successor = record.agents[1].agent_id
        assert record.agents[0].archived_name == f"archived-1-Chat-1-{first}"
        assert record.agents[0].final_event_count == 3
        assert record.agents[1].account_id == account and record.agents[1].lane == "openai"

        # The chat lists once, from its new agent, under its old title and name.
        (snapshot,) = manager.get_chat_snapshots()
        assert (snapshot.chat_id, snapshot.agent_ids) == (first, (first, successor))
        assert snapshot.active_agent.agent_id == successor and snapshot.active_agent.harness is HarnessType.CODEX
        assert (snapshot.title, snapshot.name, snapshot.handoff) == ("Chat 1", "Chat-1", None)
        archived = manager.get_agent_by_id(first)
        assert archived is not None and archived.state == "STOPPED"
        assert archived.labels["chat_seq"] == "1" and archived.labels["chat_id"] == first

        verbs = [line.split(" ")[0] for line in argv_log.read_text().splitlines()]
        assert verbs[0] == "rename" and sorted(verbs[1:]) == ["create", "stop"]
        assert sent[0][0] == first and sent[0][1].startswith("/handoff-summary ")
        # The prompt reached the successor through the send path, with the message at its end.
        assert sent[1][0] == successor and sent[1][2].startswith("handoff-prompt-")
        assert sent[1][1].endswith("Carry on in Codex\n")
        assert "--message" not in argv_log.read_text()
    finally:
        manager.stop()


def test_a_handoff_off_an_agent_of_a_recurrence_creates_its_successor_in_the_same_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A switch inside a recurrence passes the retiring agent's ``recurrence_id`` label on, as the successor's label
    and variable, and its ``recurrence_seq`` label with it. Both are copied, not made from the retiring agent's id:
    here the recurrence began on an earlier agent."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    recurrence_id = f"recurrence-agent-{uuid4().hex}"
    seed_agent_state(
        manager,
        first,
        name="Chat-1",
        labels={
            "display_name": "Chat 1",
            "account": "acct-anthropic",
            RECURRENCE_ID_LABEL_KEY: recurrence_id,
            RECURRENCE_SEQ_LABEL_KEY: "3",
        },
    )
    try:
        manager.begin_handoff(ChatId(first), _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        record = _wait_until_settled(store, ChatId(first))
        successor = manager.get_agent_by_id(record.agents[1].agent_id)
    finally:
        manager.stop()

    create_line = next(line for line in argv_log.read_text().splitlines() if line.startswith("create "))
    assert f"--label recurrence_id={recurrence_id}" in create_line
    assert "--label recurrence_seq=3" in create_line
    assert f"--env MINDS_RECURRENCE_ID={recurrence_id}" in create_line
    assert successor is not None and successor.labels[RECURRENCE_ID_LABEL_KEY] == recurrence_id
    assert successor.labels[RECURRENCE_SEQ_LABEL_KEY] == "3"


def test_the_record_an_ordinary_chats_first_handoff_writes_begins_its_first_agent_when_mngr_created_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A chat no key points at keeps the start its first agent always had on the record: mngr's create time, which
    only a key's chat still on recurrence 1 replaces with the time that recurrence began."""
    sent: list[tuple[str, str, str]] = []
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    created_at = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)
    listed = _agent_details(
        "Chat-1",
        agent_id=MngrAgentId(first),
        labels={"user_created": "true", "display_name": "Chat 1", "account": "acct-anthropic"},
        create_time=created_at,
    )
    manager._handle_observe_event(make_agent_state_event(listed))
    try:
        manager.begin_handoff(ChatId(first), _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        record = _wait_until_settled(store, ChatId(first))
    finally:
        manager.stop()

    assert (record.agents[0].agent_id, record.agents[0].started_at) == (first, created_at)


def test_a_handoff_off_an_agent_of_no_recurrence_creates_its_successor_exactly_as_before(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A retiring agent without the ``recurrence_id`` label passes nothing on, which is every ordinary chat's agent and
    every agent an older build made, so the successor's create names no recurrence."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    account = _openai_account()
    try:
        manager.begin_handoff(ChatId(first), account, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        successor_id = _wait_until_settled(store, ChatId(first)).agents[1].agent_id
        successor = manager.get_agent_by_id(successor_id)
        binding = " ".join(
            _account_binding_args(HarnessType.CODEX, account, manager._get_agent_state_dir(successor_id))
        )
    finally:
        manager.stop()

    create_line = next(line for line in argv_log.read_text().splitlines() if line.startswith("create "))
    assert create_line == (
        f"create Chat-1 --id {successor_id} --transfer none --type codex --template chat --label user_created=true "
        f"--label display_name=Chat 1 --env MINDS_CHAT_ID={first} --no-connect {binding} "
        f"--label chat_id={first} --label chat_seq=2 --label autocompact=on"
    )
    assert successor is not None and RECURRENCE_ID_LABEL_KEY not in successor.labels


_A_RECURRENCE_ID: Final[str] = "recurrence-agent-0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize(
    "recurrence_labels",
    [
        {RECURRENCE_ID_LABEL_KEY: "morning", RECURRENCE_SEQ_LABEL_KEY: "1"},
        {RECURRENCE_ID_LABEL_KEY: _A_RECURRENCE_ID},
        {RECURRENCE_ID_LABEL_KEY: _A_RECURRENCE_ID, RECURRENCE_SEQ_LABEL_KEY: "first"},
        {RECURRENCE_ID_LABEL_KEY: _A_RECURRENCE_ID, RECURRENCE_SEQ_LABEL_KEY: "0"},
    ],
    ids=["id-names-no-recurrence", "no-number", "number-not-a-number", "number-below-1"],
)
def test_a_handoff_off_an_agent_whose_recurrence_labels_name_no_recurrence_goes_ahead_and_passes_nothing_on(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, recurrence_labels: dict[str, str]
) -> None:
    """Labels set by hand, or under names a later build no longer reads, do not stop the user's switch."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(
        manager,
        first,
        name="Chat-1",
        labels={"display_name": "Chat 1", "account": "acct-anthropic", **recurrence_labels},
    )
    try:
        manager.begin_handoff(ChatId(first), _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        record = _wait_until_settled(store, ChatId(first))
    finally:
        manager.stop()

    assert [entry.harness for entry in record.agents] == [HarnessType.CLAUDE, HarnessType.CODEX]
    create_line = next(line for line in argv_log.read_text().splitlines() if line.startswith("create "))
    assert RECURRENCE_ID_LABEL_KEY not in create_line and RECURRENCE_ID_ENV_VAR not in create_line
    assert RECURRENCE_SEQ_LABEL_KEY not in create_line


def test_a_fresh_start_switch_is_pushed_as_one_so_the_page_shows_no_handoff(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Every snapshot pushed while a chat with no user turn moves to another provider says it is a fresh start."""
    sent: list[tuple[str, str, str]] = []
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent, has_user_turn=False)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    pushes = broadcaster.register()
    try:
        manager.begin_handoff(ChatId(first), _openai_account(), "", "m-1", HeldSendOrigin.CLIENT)
        _wait_until_settled(store, ChatId(first))
    finally:
        manager.stop()
    switching = []
    while not pushes.empty():
        raw = pushes.get_nowait()
        assert raw is not None
        message = json.loads(raw)
        if message["type"] == "chats_updated":
            switching.extend(chat["handoff"] for chat in message["chats"] if chat["handoff"] is not None)
    assert switching
    assert all(handoff["is_fresh_start"] for handoff in switching)


def test_a_handoff_off_an_agent_with_no_user_turn_is_a_fresh_start(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Nothing to summarize: no request goes out, no prompt is written, and the confirming message (or nothing,
    for a switch made from the provider menu) reaches the successor as an ordinary send."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent, has_user_turn=False)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    try:
        phase, _block = manager.begin_handoff(ChatId(first), _openai_account(), "", "m-1", HeldSendOrigin.CLIENT)
        assert phase is HandoffPhase.SUMMARIZING
        record = _wait_until_settled(store, ChatId(first))
        assert [entry.harness for entry in record.agents] == [HarnessType.CLAUDE, HarnessType.CODEX]
        assert [entry.is_fresh_start for entry in record.agents] == [False, True]
        assert sent == []
        assert not (tmp_path / "chats" / first / "summaries").exists()
        verbs = [line.split(" ")[0] for line in argv_log.read_text().splitlines()]
        assert verbs[0] == "rename" and sorted(verbs[1:]) == ["create", "stop"]
        # The snapshot never listed a confirming message, since none was typed.
        assert manager.get_handoff_state(ChatId(first)) is None
    finally:
        manager.stop()


def test_a_handoff_moves_the_workspaces_create_defaults_to_the_target_account(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Workers and automations launch on the most recently used account, so a chat moved off an account
    must not leave them on it."""
    sent: list[tuple[str, str, str]] = []
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    source, _ = mint_account_dir()
    commit_account(source, "anthropic", "Anthropic")
    target = _openai_account()
    # The chat was created on the source account, which made it the most recently used one.
    set_mru(source)
    assert read_create_defaults_type(create_defaults_path()) == "claude"
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": source})
    try:
        manager.begin_handoff(ChatId(first), target, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        _wait_until_settled(store, ChatId(first))

        assert read_index().mru == target
        assert read_create_defaults_type(create_defaults_path()) == "codex"
        create = tomllib.loads(create_defaults_path().read_text())["commands"]["create"]
        assert create["label__extend"] == [f"account={target}"]
    finally:
        manager.stop()


def _verbs_besides_stops(verbs: list[str]) -> list[str]:
    """The mngr verbs in order without the retiring agent's stops, which run on a thread of their own beside the
    create and so land anywhere among the rest."""
    return [verb for verb in verbs if verb != "stop"]


def test_a_model_pick_the_successor_cannot_take_fails_the_switch_at_the_model_step_and_a_retry_adopts_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The recording mngr's successor has no daemon and no sidecar, so its option set is empty and the pick is
    unknown: the switch fails after the create, the page names the pick, a retry on the same account runs no
    second create, and a retry on another account destroys the successor and creates afresh."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    evicted: list[str] = []
    manager.set_watcher_eviction_callback(evicted.append)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    chat_id = ChatId(first)
    pick = ModelPick(model_id="gpt-6-astra", effort="high")
    try:
        manager.begin_handoff(chat_id, _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT, pick)

        def is_failed() -> bool:
            record = store.read(chat_id)
            return record is not None and record.handoff is not None and record.handoff.phase is HandoffPhase.FAILED

        wait_for(is_failed, timeout=15.0)
        record = store.read(chat_id)
        assert record is not None and record.handoff is not None
        assert record.handoff.failed_step is HandoffFailedStep.MODEL
        assert record.handoff.error == "Unknown model 'gpt-6-astra'"
        assert record.handoff.model_pick == pick
        successor = record.handoff.next_agent_id
        # The successor exists and is tracked, hidden inside its chat rather than listed as one of its own.
        assert manager.get_agent_by_id(successor) is not None
        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.ERROR and snapshot.handoff is not None
        assert snapshot.handoff.failed_step is HandoffFailedStep.MODEL
        verbs = [line.split(" ")[0] for line in argv_log.read_text().splitlines()]
        assert _verbs_besides_stops(verbs) == ["rename", "create"] and verbs.count("stop") == 1
        # Only the summary request went out: the prompt waits for the pick.
        assert [message_id for _agent, _text, message_id in sent] == [f"handoff-summary-{record.handoff.handoff_id}"]

        # A retry on the same account adopts the successor: no create, the pick fails again the same way. Each
        # attempt stops the retiring agent again.
        assert manager.retry_handoff(chat_id, record.handoff.target_account_id) is HandoffPhase.SWITCHING
        wait_for(is_failed, timeout=15.0)
        verbs = [line.split(" ")[0] for line in argv_log.read_text().splitlines()]
        assert _verbs_besides_stops(verbs) == ["rename", "create"] and verbs.count("stop") == 2

        # A retry on another account of the same harness keeps the pick, destroys the successor, and
        # creates afresh under the same pre-minted id.
        assert manager.retry_handoff(chat_id, _openai_account()) is HandoffPhase.SWITCHING
        wait_for(is_failed, timeout=15.0)
        verbs = [line.split(" ")[0] for line in argv_log.read_text().splitlines()]
        assert _verbs_besides_stops(verbs) == ["rename", "create", "destroy", "create"] and verbs.count("stop") == 3
        assert f"destroy {successor} --force" in argv_log.read_text().splitlines()
        creates = [line for line in argv_log.read_text().splitlines() if line.split(" ")[0] == "create"]
        assert creates[-1].split(" ")[3] == successor
        retried = store.read(chat_id)
        assert retried is not None and retried.handoff is not None and retried.handoff.model_pick == pick
        # Discarding it forgot it the way a destroy does, trackers and resident transcript included,
        # rather than only dropping it from the tracked list.
        assert evicted == [successor]
    finally:
        manager.stop()


def test_a_switch_that_failed_after_its_successor_was_adopted_retries_only_where_the_chat_moved(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A delivery refused past the adoption leaves the successor as the chat's own agent, with only the
    deliveries left to do. A retry naming another account is refused: destroying that agent to create
    another under the same id would take the chat's agent away and leave the create step skipped (its
    guard reads the record's last entry), so the chat would list nothing at all."""
    sent: list[tuple[str, str, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        # The prompt goes out after the successor is on the record; failing it is how a real
        # refusal past the point of no return lands (a record write, ensure_watcher, a held send).
        if message_id.startswith("handoff-prompt-"):
            raise OSError("the successor's pane went away")
        sent.append((agent_info.id, text, message_id))
        write_summary_for_request(text)
        return SendOutcome.OK

    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(
        broadcaster,
        chat_record_store=store,
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
        prompt_template_path=CONTINUE_CHAT_TEMPLATE_PATH,
    )
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: _TranscriptWithUserTurn(["e-1", "e-2", "e-3"]),
            drain_to_composer=lambda agent_info: "queued text",
            deliver=deliver,
        )
    )
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    chat_id = ChatId(first)
    try:
        manager.begin_handoff(chat_id, _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)

        def is_failed() -> bool:
            record = store.read(chat_id)
            return record is not None and record.handoff is not None and record.handoff.phase is HandoffPhase.FAILED

        wait_for(is_failed, timeout=15.0)
        record = store.read(chat_id)
        assert record is not None and record.handoff is not None
        successor = record.handoff.next_agent_id
        assert record.agents[-1].agent_id == successor

        with pytest.raises(HandoffError):
            manager.retry_handoff(chat_id, _openai_account())

        # Refused before anything was written or destroyed: the chat still runs on its successor.
        assert "destroy" not in argv_log.read_text()
        refused = store.read(chat_id)
        assert refused is not None and refused.handoff is not None
        assert refused.handoff.phase is HandoffPhase.FAILED
        assert refused.handoff.next_agent_id == successor
        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.active_agent.agent_id == successor
    finally:
        manager.stop()


def test_a_rebind_carries_a_model_pick_to_the_restarted_agent_and_a_refused_pick_retries_only_the_pick(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A switch that keeps the agent takes a pick too: once the agent is back on the new account, the pick goes to it
    through the model bar's own path before the confirming message. A pick the agent's options do not hold fails
    the switch at the model step, and its retry runs no second restart."""
    sent: list[tuple[str, str, str]] = []
    messenger = RecordingMngrMessenger()
    manager, store, argv_log, agent_id, first_account, second_account = _rebind_manager(
        broadcaster, tmp_path, monkeypatch, sent, messenger=messenger
    )
    chat_id = ChatId(agent_id)
    try:
        kind, _phase, _block = manager.begin_switch(
            chat_id,
            second_account,
            "Carry on here",
            "m-1",
            HeldSendOrigin.CLIENT,
            model_pick=ModelPick(model_id="haiku", effort="low"),
        )
        assert kind is TransitionKind.REBIND
        wait_for(lambda: manager.get_handoff_state(chat_id) is None, timeout=15.0)
        assert [message for _agent, message in messenger.sent] == ["/model haiku", "/effort low", "/fast off"]
        assert {agent for agent, _message in messenger.sent} == {agent_id}
        assert sent == [(agent_id, "Carry on here", "m-1")]
        assert store.read(chat_id) is None

        manager.begin_switch(
            chat_id,
            first_account,
            "And back",
            "m-2",
            HeldSendOrigin.CLIENT,
            model_pick=ModelPick(model_id="gpt-6-astra", effort="high"),
        )

        def is_failed() -> bool:
            state = manager.get_handoff_state(chat_id)
            return state is not None and state.phase is HandoffPhase.FAILED

        wait_for(is_failed, timeout=15.0)
        failed = manager.get_handoff_state(chat_id)
        assert failed is not None and failed.kind is TransitionKind.REBIND
        assert failed.failed_step is HandoffFailedStep.MODEL and failed.error == "Unknown model 'gpt-6-astra'"
        # The restart landed before the pick was tried, and the confirming message waits for the pick.
        assert [line.split(" ")[0] for line in argv_log.read_text().splitlines()] == ["stop", "label", "start"] * 2
        assert sent == [(agent_id, "Carry on here", "m-1")]

        assert manager.retry_handoff(chat_id, first_account) is HandoffPhase.RESTARTING
        wait_for(is_failed, timeout=15.0)
        assert [line.split(" ")[0] for line in argv_log.read_text().splitlines()] == ["stop", "label", "start"] * 2
    finally:
        manager.stop()


def _converging_chat(
    manager: AgentManager,
    store: InMemoryChatRecordStore,
    *,
    phase: HandoffPhase,
    is_retiring_archived: bool,
    target_account_id: str = "acct-openai",
) -> tuple[str, str]:
    """A one-agent chat whose record carries a handoff in ``phase``; returns the agent id and the successor's."""
    first, successor = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    entry = make_chat_agent_entry(1, first, is_archived=is_retiring_archived)
    seed_agent_state(
        manager,
        first,
        name=entry.archived_name if is_retiring_archived and entry.archived_name is not None else "Chat-1",
        state="STOPPED" if is_retiring_archived else "RUNNING",
        labels={
            "display_name": "Chat 1",
            "account": "acct-anthropic",
            **({"archived_at": "2026-09-01T13:01:00+00:00"} if is_retiring_archived else {}),
        },
    )
    handoff = make_chat_handoff_record(
        retiring_seq=1, next_agent_id=successor, phase=phase, target_account_id=target_account_id
    )
    if phase in (HandoffPhase.SWITCHING, HandoffPhase.FAILED):
        handoff = handoff.model_copy_update(
            to_update(handoff.field_ref().held_sends, ()),
            to_update(handoff.field_ref().prompt, "the stored prompt"),
            to_update(handoff.field_ref().summary_outcome, SummaryOutcome.WRITTEN),
            to_update(
                handoff.field_ref().error, "mngr create exited with code 3" if phase is HandoffPhase.FAILED else None
            ),
        )
    store.write(ChatRecord(chat_id=ChatId(first), agents=(entry,), handoff=handoff))
    manager.refresh_chat_records()
    return first, successor


def test_a_landed_handoff_reads_as_its_successor_and_a_wait_on_it_ends_with_the_delivery(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """Once the successor is the chat's last member, only the deliveries to it remain: the chat's status is the
    successor's own, and a request waiting on the switch goes ahead the moment the record lets the switch go."""
    sent: list[tuple[str, str, str]] = []
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first, successor = _converging_chat(manager, store, phase=HandoffPhase.SWITCHING, is_retiring_archived=True)
    chat_id = ChatId(first)
    seed_agent_state(
        manager,
        successor,
        name="Chat-1",
        labels={"display_name": "Chat 1", "account": "acct-openai"},
        harness=HarnessType.CODEX,
        activity_state=ActivityState.IDLE,
    )
    try:
        before = manager.get_handoff_state(chat_id)
        assert before is not None and before.has_landed is False
        # Not landed: nothing to wait for, and the chat still converges.
        assert manager.wait_for_landed_switch(chat_id, timeout=0.0) is False

        record = store.read(chat_id)
        assert record is not None and record.handoff is not None
        landed = record.model_copy_update(
            to_update(
                record.field_ref().agents,
                (*record.agents, make_chat_agent_entry(2, successor, is_archived=False, harness=HarnessType.CODEX)),
            )
        )
        store.write(landed)
        manager.refresh_chat_records()
        state = manager.get_handoff_state(chat_id)
        assert state is not None and state.has_landed is True
        snapshot = manager.get_chat_snapshot(first)
        assert snapshot is not None and snapshot.active_agent.agent_id == successor
        assert snapshot.status is ChatStatus.IDLE
        assert manager.wait_for_landed_switch(chat_id, timeout=0.05) is False

        outcomes: list[bool] = []
        waiter = ObservableThread(
            target=lambda: outcomes.append(manager.wait_for_landed_switch(chat_id, timeout=10.0)), name="waiter"
        )
        waiter.start()
        waiter.join(timeout=0.2)
        assert waiter.is_alive() and outcomes == []
        store.write(landed.model_copy_update(to_update(landed.field_ref().handoff, None)))
        manager.refresh_chat_records()
        waiter.join(timeout=5.0)
        assert outcomes == [True]
    finally:
        manager.stop()


def test_a_converging_chat_holds_sends_refuses_the_verbs_and_can_be_cancelled(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first, _successor = _converging_chat(manager, store, phase=HandoffPhase.SUMMARIZING, is_retiring_archived=False)
    chat_id = ChatId(first)
    try:
        assert manager.hold_send(chat_id, "m-2", "and this", HeldSendOrigin.SCRIPT) is HandoffPhase.SUMMARIZING
        # A retried send is not held twice; a chat that is not converging is not held at all.
        assert manager.hold_send(chat_id, "m-2", "and this", HeldSendOrigin.SCRIPT) is HandoffPhase.SUMMARIZING
        assert manager.hold_send(ChatId(f"agent-{uuid4().hex}"), "m-3", "x", HeldSendOrigin.SCRIPT) is None
        record = store.read(chat_id)
        assert record is not None and record.handoff is not None
        assert [held.message_id for held in record.handoff.held_sends] == ["trigger-1", "m-2"]

        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.WORKING
        assert snapshot.handoff is not None and snapshot.handoff.phase is HandoffPhase.SUMMARIZING
        assert manager.get_handoff_state(chat_id) == snapshot.handoff

        with pytest.raises(ChatConvergingError):
            manager.stop_chat(chat_id)
        with pytest.raises(ChatConvergingError):
            manager.rename_chat(first, "Other")
        with pytest.raises(ChatConvergingError):
            manager.begin_handoff(chat_id, _openai_account(), "again", "m-4", HeldSendOrigin.CLIENT)

        # Cancel: the trigger comes back, the other held send goes to the agent the chat stays on, and a
        # first-handoff record disappears so the chat is its one agent again.
        assert manager.cancel_handoff(chat_id) == "Carry on in Codex"
        assert store.read(chat_id) is None
        wait_for(lambda: (first, "and this", "m-2") in sent, timeout=5.0)
        assert manager.get_chat_snapshot(first) is not None and manager.get_handoff_state(chat_id) is None
        with pytest.raises(HandoffError):
            manager.cancel_handoff(chat_id)
        assert not argv_log.exists()
    finally:
        manager.stop()


def test_a_switch_keeps_listing_each_held_send_it_has_delivered_until_it_is_done(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The switch takes each held send off its list as it delivers it, before its turn can reach the transcript, so
    the page goes on showing it from the snapshot: the snapshot lists it until the switch is done, and is pushed as each
    send is taken, so the page knows which are delivered. A send that did not land has no turn to wait for, so it stops
    being listed."""
    sent: list[tuple[str, str, str]] = []
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent, has_user_turn=False)
    first = f"agent-{uuid4().hex}"
    chat_id = ChatId(first)
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    is_delivering_trigger = threading.Event()
    is_follow_up_held = threading.Event()
    is_delivering_last = threading.Event()
    is_last_retried = threading.Event()
    listed_while_delivering: dict[str, list[tuple[str, bool]]] = {}
    q = broadcaster.register()
    pushed: list[dict[str, Any]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        latest = _last_chats_updated(_drain(q))
        if latest is not None:
            pushed[:] = [latest]
        [snapshot] = [chat for chat in pushed[0]["chats"] if chat["chat_id"] == chat_id]
        listed_while_delivering[message_id] = [
            (held["message_id"], held["is_delivered"]) for held in snapshot["handoff"]["held_sends"]
        ]
        if message_id == "m-1":
            is_delivering_trigger.set()
            is_follow_up_held.wait(timeout=10.0)
        if message_id == "m-3":
            is_delivering_last.set()
            is_last_retried.wait(timeout=10.0)
        sent.append((agent_info.id, text, message_id))
        return SendOutcome.FAILED if message_id == "m-2" else SendOutcome.OK

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader(["e-1"]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    try:
        manager.begin_handoff(chat_id, _openai_account(), "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        wait_for(is_delivering_trigger.is_set, timeout=15.0)
        assert manager.hold_send(chat_id, "m-2", "and this", HeldSendOrigin.CLIENT) is HandoffPhase.SWITCHING
        assert manager.hold_send(chat_id, "m-3", "and that", HeldSendOrigin.CLIENT) is HandoffPhase.SWITCHING
        is_follow_up_held.set()
        wait_for(is_delivering_last.is_set, timeout=15.0)
        # A client retrying a send the switch has already taken to deliver does not have it delivered again.
        assert manager.hold_send(chat_id, "m-3", "and that", HeldSendOrigin.CLIENT) is HandoffPhase.SWITCHING
        is_last_retried.set()
        _wait_until_settled(store, chat_id)
        assert [message_id for _agent, _text, message_id in sent] == ["m-1", "m-2", "m-3"]
        assert listed_while_delivering == {
            "m-1": [("m-1", True)],
            "m-2": [("m-1", True), ("m-2", True), ("m-3", False)],
            "m-3": [("m-1", True), ("m-3", True)],
        }
        assert manager.get_handoff_state(chat_id) is None
    finally:
        manager.stop()


def test_a_held_background_task_report_carries_the_notice_it_renders_as(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first, _successor = _converging_chat(manager, store, phase=HandoffPhase.SUMMARIZING, is_retiring_archived=False)
    chat_id = ChatId(first)
    report = (
        "<background-task-report>\n<summary>Wait for the worker (finished)</summary>\n"
        "Exit code: 0\n</background-task-report>"
    )
    try:
        manager.hold_send(chat_id, "m-report", report, HeldSendOrigin.SCRIPT)
        handoff = manager.get_handoff_state(chat_id)
        assert handoff is not None
        trigger, held_report = handoff.held_sends
        assert trigger.display is None
        assert (held_report.text, held_report.display, held_report.display_label, held_report.display_body) == (
            report,
            DisplayKind.NOTICE,
            "Background task",
            "Wait for the worker (finished)",
        )
    finally:
        manager.stop()


def test_a_failed_handoff_lists_as_an_error_and_a_retry_creates_the_successor(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first, successor = _converging_chat(manager, store, phase=HandoffPhase.FAILED, is_retiring_archived=True)
    chat_id = ChatId(first)
    try:
        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.status is ChatStatus.ERROR
        assert snapshot.handoff is not None and snapshot.handoff.error == "mngr create exited with code 3"
        # The stand-in already carries its archival name; the snapshot still says what the chat is called.
        assert (snapshot.title, snapshot.name) == ("Chat 1", "Chat-1")
        with pytest.raises(ChatConvergingError, match="switch to Codex can no longer be called off"):
            manager.cancel_handoff(chat_id)
        # The trigger already rides the stored prompt: a retried send with its id is not held again.
        assert (
            manager.hold_send(chat_id, "trigger-1", "Carry on in Codex", HeldSendOrigin.CLIENT) is HandoffPhase.FAILED
        )
        failed = store.read(chat_id)
        assert failed is not None and failed.handoff is not None and failed.handoff.held_sends == ()

        assert manager.retry_handoff(chat_id, _openai_account()) is HandoffPhase.SWITCHING
        record = _wait_until_settled(store, chat_id)
        assert [entry.agent_id for entry in record.agents] == [first, successor]
        verbs = [line.split(" ")[0] for line in argv_log.read_text().splitlines()]
        assert sorted(verbs) == ["create", "stop"]
        assert f"--id {successor}" in argv_log.read_text()
        assert manager.get_chat_snapshot(first) is not None
        with pytest.raises(HandoffError):
            manager.retry_handoff(chat_id, _openai_account())
    finally:
        manager.stop()


def test_destroying_one_agent_runs_the_shared_destroy_and_reports_a_refusal(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, false_binary: str
) -> None:
    """The handoff's destroy of a half-made successor is the chat destroy's own ``mngr destroy --force``, by id."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary)
    refusing = AgentManager.build(broadcaster, mngr_binary=false_binary)
    agent_id = f"agent-{uuid4().hex}"
    try:
        manager.destroy_agent_process(agent_id)
        assert argv_log.read_text().splitlines() == [f"destroy {agent_id} --force"]
        with pytest.raises(AgentDestroyError, match=f"Failed to destroy agent '{agent_id}'"):
            refusing.destroy_agent_process(agent_id)
    finally:
        manager.stop()
        refusing.stop()


def test_an_unfinished_handoff_resumes_when_the_manager_starts(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first, successor = _converging_chat(
        manager, store, phase=HandoffPhase.SWITCHING, is_retiring_archived=True, target_account_id=_openai_account()
    )
    try:
        manager._resume_handoffs()
        record = _wait_until_settled(store, ChatId(first))
        assert [entry.agent_id for entry in record.agents] == [first, successor]
        assert sorted(line.split(" ")[0] for line in argv_log.read_text().splitlines()) == ["create", "stop"]
    finally:
        manager.stop()


def test_a_successor_being_made_is_its_chats_and_not_a_chat_of_its_own(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The observe stream tracks the successor as soon as mngr lists it, before the record appends it;
    the chat keeps listing once, from the retiring stand-in, the successor resolves to that chat, and
    destroying the chat takes the successor with it."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first, successor = _converging_chat(manager, store, phase=HandoffPhase.SWITCHING, is_retiring_archived=True)
    seed_agent_state(
        manager,
        successor,
        name="Chat-1",
        harness=HarnessType.CODEX,
        labels={"display_name": "Chat 1", "chat_id": first, "chat_seq": "2"},
    )
    try:
        (snapshot,) = manager.get_chat_snapshots()
        assert (snapshot.chat_id, snapshot.active_agent.agent_id, snapshot.status) == (
            first,
            first,
            ChatStatus.WORKING,
        )
        assert manager.get_chat_snapshot(successor) is None
        assert manager.get_active_agent_info(ChatId(successor)) is None
        assert manager.chat_id_of_agent(successor) == ChatId(first)

        manager.destroy_chat(ChatId(first))
        assert argv_log.read_text().splitlines() == [f"destroy {first} {successor} --force"]
        assert manager.get_agent_by_id(successor) is None and store.read(ChatId(first)) is None
    finally:
        manager.stop()


def test_a_handoff_is_refused_for_the_wrong_targets(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, _store, _argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    anthropic_id, _ = mint_account_dir()
    commit_account(anthropic_id, "anthropic", "Anthropic")
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": anthropic_id})
    try:
        with pytest.raises(HandoffError, match="already runs on account"):
            manager.begin_handoff(ChatId(first), anthropic_id, "hi", "m-1", HeldSendOrigin.CLIENT)
        with pytest.raises(HandoffError):
            manager.begin_handoff(ChatId(first), "acct-missing", "hi", "m-1", HeldSendOrigin.CLIENT)
        # A row naming a lane this build no longer has is refused by name, not as "no such account".
        retired_lane_id, _ = mint_account_dir()
        commit_account(retired_lane_id, "lane-this-build-lacks", "Elsewhere")
        with pytest.raises(HandoffError, match="lane this build does not have"):
            manager.begin_switch(ChatId(first), retired_lane_id, "hi", "m-1", HeldSendOrigin.CLIENT)
        with pytest.raises(HandoffError, match="no active agent"):
            manager.begin_handoff(
                ChatId(f"agent-{uuid4().hex}"), _openai_account(), "hi", "m-1", HeldSendOrigin.CLIENT
            )
        assert sent == []
    finally:
        manager.stop()


def test_a_secondary_chat_refuses_every_switch(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    """A preview's chat records are a scratch copy, so a switch from it would split the live chat's view."""
    sent: list[tuple[str, str, str]] = []
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(
        broadcaster,
        chat_record_store=InMemoryChatRecordStore(),
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
        prompt_template_path=CONTINUE_CHAT_TEMPLATE_PATH,
        is_secondary=True,
    )
    manager.set_handoff_capabilities(_handoff_capabilities(sent))
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    try:
        with pytest.raises(HandoffError, match="from a preview"):
            manager.begin_switch(ChatId(first), _openai_account(), "hi", "m-1", HeldSendOrigin.CLIENT)
        with pytest.raises(HandoffError, match="from a preview"):
            manager.cancel_handoff(ChatId(first))
        with pytest.raises(HandoffError, match="from a preview"):
            manager.retry_handoff(ChatId(first), _openai_account())
        assert manager.get_handoff_state(ChatId(first)) is None
        assert sent == []
        assert not argv_log.exists() or argv_log.read_text() == ""
    finally:
        manager.stop()


class _KeepingRecordStore(InMemoryChatRecordStore):
    """An in-memory record store that also keeps every record written to it, oldest first."""

    writes: list[ChatRecord] = Field(default_factory=list, description="Every record written, oldest first")

    def write(self, record: ChatRecord) -> None:
        self.writes.append(record)
        super().write(record)


def _written_states(store: _KeepingRecordStore) -> list[str]:
    """Each record a switch wrote, in order: its agents, open or closed, then where its handoff stood."""
    states: list[str] = []
    for record in store.writes:
        agents = "+".join("open" if entry.ended_at is None else "closed" for entry in record.agents)
        handoff = record.handoff
        if handoff is None:
            states.append(f"{agents} settled")
            continue
        states.append(
            f"{agents} {handoff.phase.value} held={len(handoff.held_sends)} "
            f"delivered={len(handoff.delivered_sends)} prompted={handoff.is_prompt_delivered}"
        )
    return states


def _switched_chat(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    mngr_binary: str,
    sent: list[tuple[str, str, str]],
    published_switches: list[tuple[str, int]],
    has_user_turn: bool = True,
) -> tuple[AgentManager, _KeepingRecordStore, str]:
    """A manager over ``mngr_binary`` whose record writes, and the switches it publishes as their chat and the
    retiring agent's seq, are kept, tracking one claude chat filed in a project; returns it with its store and the
    chat's agent id."""
    store = _KeepingRecordStore()
    manager = AgentManager.build(
        broadcaster,
        chat_record_store=store,
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
        prompt_template_path=CONTINUE_CHAT_TEMPLATE_PATH,
        messenger=RecordingMngrMessenger(),
    )
    manager.set_handoff_capabilities(_handoff_capabilities(sent, has_user_turn=has_user_turn))

    def publish_switch(chat_id: ChatId, retiring_seq: int, append_successor: Callable[[], object]) -> None:
        append_successor()
        published_switches.append((str(chat_id), retiring_seq))

    manager.set_switch_publisher(publish_switch)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(
        manager,
        first,
        name="Chat-1",
        labels={"display_name": "Chat 1", "account": "acct-anthropic", "project": "inbox"},
    )
    return manager, store, first


def _successor_create_line(manager: AgentManager, first: str, successor: str, account: str) -> str:
    """The ``mngr create`` a recording mngr logs for the codex successor of the chat ``_switched_chat`` tracks."""
    command = manager._build_successor_create_command(
        SuccessorCreateSpec(
            name="Chat 1",
            chat_id=ChatId(first),
            agent_id=successor,
            harness=HarnessType.CODEX,
            project_id="inbox",
            account_id=account,
            extra_labels=(f"chat_id={first}", "chat_seq=2", manager.get_autocompact_state(ChatId(first)).label),
        )
    )
    return " ".join(command[1:])


def test_a_handoff_asks_mngr_for_a_rename_a_stop_and_a_create_and_writes_its_record_step_by_step(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A handoff with a summary, end to end through the manager: each mngr command with its arguments, each state
    the record is written in, and the switch published on the chat's stream between the two segments."""
    sent: list[tuple[str, str, str]] = []
    published_switches: list[tuple[str, int]] = []
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, first = _switched_chat(broadcaster, tmp_path, mngr_binary, sent, published_switches)
    account = _openai_account()
    try:
        manager.begin_handoff(ChatId(first), account, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        record = _wait_until_settled(store, ChatId(first))
        retired, adopted = record.agents
        successor = adopted.agent_id
        create_line = _successor_create_line(manager, first, successor, account)
        archived = manager.get_agent_by_id(first)
    finally:
        manager.stop()

    # The retiring agent is archived first, so the stop that runs beside the create names it by its archival name.
    archival_name = f"archived-1-Chat-1-{first}"
    assert archived is not None and retired.ended_at is not None
    rename_line, *stop_and_create = argv_log.read_text().splitlines()
    assert rename_line == (
        f"rename {first} {archival_name} --label display_name=Chat 1 (archived 1) --label chat_id={first} "
        f"--label chat_seq=1 --label archived_at={archived.labels['archived_at']}"
    )
    assert sorted(stop_and_create) == sorted([f"stop {archival_name}", create_line])
    assert "--template chat " in create_line and "--message" not in create_line
    assert _written_states(store) == [
        "open draining held=1 delivered=0 prompted=False",
        "open summarizing held=1 delivered=0 prompted=False",
        "open switching held=0 delivered=0 prompted=False",
        "closed switching held=0 delivered=0 prompted=False",
        "closed+open switching held=0 delivered=0 prompted=False",
        "closed+open switching held=0 delivered=0 prompted=True",
        "closed+open settled",
    ]
    assert (retired.archived_name, retired.final_event_count) == (archival_name, 3)
    assert (adopted.opening_message_id, adopted.opening_message, adopted.is_fresh_start) == (
        "m-1",
        "Carry on in Codex",
        False,
    )
    assert published_switches == [(first, 1)]


def test_a_fresh_start_handoff_asks_mngr_for_the_same_commands_and_delivers_its_message_as_a_held_send(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A handoff off an agent with no user turn differs from one with a summary only in what follows the
    successor's adoption: no prompt, the confirming message taken off the held list, and a record that says so."""
    sent: list[tuple[str, str, str]] = []
    published_switches: list[tuple[str, int]] = []
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, first = _switched_chat(
        broadcaster, tmp_path, mngr_binary, sent, published_switches, has_user_turn=False
    )
    account = _openai_account()
    try:
        manager.begin_handoff(ChatId(first), account, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        record = _wait_until_settled(store, ChatId(first))
        adopted = record.agents[1]
        successor = adopted.agent_id
        create_line = _successor_create_line(manager, first, successor, account)
    finally:
        manager.stop()

    rename_line, *stop_and_create = argv_log.read_text().splitlines()
    assert rename_line.startswith(f"rename {first} archived-1-Chat-1-{first} --label display_name=Chat 1 (archived 1)")
    assert sorted(stop_and_create) == sorted([f"stop archived-1-Chat-1-{first}", create_line])
    assert _written_states(store) == [
        "open draining held=1 delivered=0 prompted=False",
        "open summarizing held=1 delivered=0 prompted=False",
        "open switching held=1 delivered=0 prompted=False",
        "closed switching held=1 delivered=0 prompted=False",
        "closed+open switching held=1 delivered=0 prompted=False",
        "closed+open switching held=0 delivered=1 prompted=False",
        "closed+open settled",
    ]
    assert sent == [(successor, "Carry on in Codex", "m-1")]
    assert published_switches == [(first, 1)]
    assert (adopted.opening_message_id, adopted.opening_message, adopted.is_fresh_start) == (None, None, True)


def test_a_handoff_whose_create_fails_is_written_as_failed_and_then_closes_its_retiring_entry(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The failed phase is written as the create returns, while the stop beside it may still run; the retiring
    agent, archived and stopped all the same, has its entry closed once the stop is over."""
    sent: list[tuple[str, str, str]] = []
    published_switches: list[tuple[str, int]] = []
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    go_path.touch()
    manager, store, first = _switched_chat(broadcaster, tmp_path, mngr_binary, sent, published_switches)
    chat_id = ChatId(first)
    account = _openai_account()

    def is_retiring_entry_closed() -> bool:
        record = store.read(chat_id)
        return record is not None and record.agents[0].ended_at is not None

    try:
        manager.begin_handoff(chat_id, account, "Carry on in Codex", "m-1", HeldSendOrigin.CLIENT)
        wait_for(is_retiring_entry_closed, timeout=15.0)
        record = store.read(chat_id)
        assert record is not None and record.handoff is not None
        create_line = _successor_create_line(manager, first, record.handoff.next_agent_id, account)
        (snapshot,) = manager.get_chat_snapshots()
    finally:
        manager.stop()

    assert (record.handoff.phase, record.handoff.failed_step, record.handoff.error) == (
        HandoffPhase.FAILED,
        HandoffFailedStep.START,
        "mngr create exited with code 3",
    )
    assert [entry.agent_id for entry in record.agents] == [first]
    assert record.agents[0].archived_name == f"archived-1-Chat-1-{first}"
    assert snapshot.status is ChatStatus.ERROR
    rename_line, *stop_and_create = argv_log.read_text().splitlines()
    assert rename_line.startswith(f"rename {first} archived-1-Chat-1-{first} ")
    assert sorted(stop_and_create) == sorted([f"stop archived-1-Chat-1-{first}", create_line])
    assert _written_states(store) == [
        "open draining held=1 delivered=0 prompted=False",
        "open summarizing held=1 delivered=0 prompted=False",
        "open switching held=0 delivered=0 prompted=False",
        "open failed held=0 delivered=0 prompted=False",
        "closed failed held=0 delivered=0 prompted=False",
    ]
    assert published_switches == []


# The rebind: changing a chat's account in place (``chat_rebinds.py`` runs it; these cover the manager's side).


def _anthropic_account(display: str = "Anthropic") -> str:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", display)
    return account_id


def _rebind_manager(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sent: list[tuple[str, str, str]],
    messenger: RecordingMngrMessenger | None = None,
) -> tuple[AgentManager, InMemoryChatRecordStore, Path, str, str, str]:
    """A manager over the test's own host dir, tracking a claude chat bound to one Anthropic account with a second
    signed in; returns it with the record store, the mngr argv log, the agent id, and the two account ids."""
    host_dir = tmp_path / "host"
    monkeypatch.setenv("MNGR_HOST_DIR", str(host_dir))
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent, messenger=messenger)
    first_account, second_account = _anthropic_account(), _anthropic_account()
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Chat-1", labels={"display_name": "Chat 1", "account": first_account})
    state_dir = host_dir / "agents" / agent_id
    state_dir.mkdir(parents=True)
    (state_dir / "env").write_text(f"MNGR_AGENT_ID={agent_id}\nCLAUDE_CONFIG_DIR={account_dir(first_account)}\n")
    (state_dir / "claude_session_id_history").write_text("session-one\n")
    project_dir = account_dir(first_account) / "projects" / "-home-user-workspace"
    project_dir.mkdir(parents=True)
    (project_dir / "session-one.jsonl").write_text('{"type":"user"}\n')
    return manager, store, argv_log, agent_id, first_account, second_account


def test_a_switch_to_an_account_on_the_chats_own_lane_rebinds_the_agent_in_place(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log, agent_id, first_account, second_account = _rebind_manager(
        broadcaster, tmp_path, monkeypatch, sent
    )
    chat_id = ChatId(agent_id)
    try:
        kind, phase, block = manager.begin_switch(
            chat_id, second_account, "Carry on here", "m-1", HeldSendOrigin.CLIENT
        )
        assert (kind, phase, block) == (TransitionKind.REBIND, HandoffPhase.RESTARTING, "queued text")
        wait_for(lambda: manager.get_handoff_state(chat_id) is None, timeout=15.0)

        # stop, relabel, start: the agent stayed the chat's, on the new account.
        argv = argv_log.read_text().splitlines()
        assert argv == [
            "stop Chat-1",
            f"label {agent_id} --label account={second_account}",
            "start Chat-1 --no-resume",
        ]
        snapshot = manager.get_chat_snapshot(agent_id)
        assert snapshot is not None and snapshot.handoff is None
        assert snapshot.active_agent.account_id == second_account and snapshot.agent_ids == (agent_id,)
        assert snapshot.active_agent.state == "WAITING"
        # The env line and the session files followed the agent to the new account's folder.
        env_text = (tmp_path / "host" / "agents" / agent_id / "env").read_text()
        assert env_text == f"MNGR_AGENT_ID={agent_id}\nCLAUDE_CONFIG_DIR={account_dir(second_account)}\n"
        assert (account_dir(second_account) / "projects" / "-home-user-workspace" / "session-one.jsonl").exists()
        # The confirming message went through the ordinary send path once the agent was back; the
        # one-agent record is gone again, and the target became the most recently used account.
        assert sent == [(agent_id, "Carry on here", "m-1")]
        assert store.read(chat_id) is None
        assert read_index().mru == second_account
    finally:
        manager.stop()


def test_a_rebind_made_with_nothing_to_say_sends_nothing_once_the_agent_is_back(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A switch picked from the provider menu carries no message: the restarted agent is sent nothing, rather than
    an empty message whose delivery could never be confirmed."""
    sent: list[tuple[str, str, str]] = []
    manager, _store, _argv_log, agent_id, _first_account, second_account = _rebind_manager(
        broadcaster, tmp_path, monkeypatch, sent
    )
    chat_id = ChatId(agent_id)
    try:
        kind, _phase, _block = manager.begin_switch(chat_id, second_account, "", "m-1", HeldSendOrigin.CLIENT)
        assert kind is TransitionKind.REBIND
        state = manager.get_handoff_state(chat_id)
        assert state is None or state.held_sends == ()
        wait_for(lambda: manager.get_handoff_state(chat_id) is None, timeout=15.0)

        snapshot = manager.get_chat_snapshot(agent_id)
        assert snapshot is not None and snapshot.active_agent.account_id == second_account
        assert sent == []
    finally:
        manager.stop()


def test_the_switch_target_rule_keeps_the_agent_only_for_its_own_harness_and_lane() -> None:
    claude = AgentStateItem(id="agent-1", name="c", state="RUNNING", labels={"account": "acct-a"}, work_dir=None)
    anthropic_2 = Account(id="acct-a2", lane="anthropic", seq=2, display="Anthropic")
    openrouter = Account(id="acct-r", lane="openrouter", seq=1, display="OpenRouter")
    opencode_go = Account(id="acct-g", lane="opencode-go", seq=1, display="Opencode Go")
    first_anthropic, _ = mint_account_dir()
    commit_account(first_anthropic, "anthropic", "Anthropic")
    first_openrouter, _ = mint_account_dir()
    commit_account(first_openrouter, "openrouter", "OpenRouter")
    bound_claude = claude.model_copy_update(to_update(claude.field_ref().labels, {"account": first_anthropic}))
    pi = AgentStateItem(
        id="agent-2",
        name="p",
        state="RUNNING",
        labels={"account": first_openrouter},
        work_dir=None,
        harness=HarnessType.PI_CODING,
    )

    def target(account: Account, harness: HarnessType) -> _SwitchTarget:
        return _SwitchTarget(account=account, harness=harness, label=account.display)

    assert is_rebind_target(bound_claude, target(anthropic_2, HarnessType.CLAUDE)) is True
    assert is_rebind_target(bound_claude, target(openrouter, HarnessType.PI_CODING)) is False
    # Two lanes on one harness: a move between them replaces the agent.
    assert is_rebind_target(pi, target(opencode_go, HarnessType.PI_CODING)) is False
    assert (
        is_rebind_target(
            pi,
            target(
                openrouter.model_copy_update(to_update(openrouter.field_ref().id, "acct-r2")), HarnessType.PI_CODING
            ),
        )
        is True
    )
    # An agent whose account label names a deleted account has no lane to match.
    assert is_rebind_target(claude, target(anthropic_2, HarnessType.CLAUDE)) is False
    unscoped = AgentStateItem(
        id="agent-3", name="o", state="RUNNING", labels={}, work_dir=None, harness=HarnessType.OPENCODE
    )
    assert is_rebind_target(unscoped, target(anthropic_2, HarnessType.OPENCODE)) is False


def test_a_retry_on_an_unwired_manager_leaves_the_failed_phase_as_it_is(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The refusal comes before anything is written: the page keeps its failed notice and its retry."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    store = InMemoryChatRecordStore()
    manager = AgentManager.build(broadcaster, chat_record_store=store, mngr_binary=mngr_binary)
    first_account, second_account = _anthropic_account(), _anthropic_account()
    agent_id = f"agent-{uuid4().hex}"
    chat_id = ChatId(agent_id)
    seed_agent_state(manager, agent_id, name="Chat-1", labels={"display_name": "Chat 1", "account": first_account})
    failed = make_chat_rebind_record(agent_id=agent_id, phase=HandoffPhase.FAILED, target_account_id=second_account)
    store.write(
        ChatRecord(
            chat_id=chat_id,
            agents=(make_chat_agent_entry(1, agent_id, is_archived=False, account_id=first_account),),
            rebind=failed,
        )
    )
    manager.refresh_chat_records()
    try:
        with pytest.raises(HandoffError, match="not wired"):
            manager.retry_handoff(chat_id, second_account)
        assert store.read(chat_id) == ChatRecord(
            chat_id=chat_id,
            agents=(make_chat_agent_entry(1, agent_id, is_archived=False, account_id=first_account),),
            rebind=failed,
        )
    finally:
        manager.stop()


def test_a_rebind_cannot_be_cancelled_holds_sends_and_retries_only_on_its_own_lane(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log, agent_id, first_account, second_account = _rebind_manager(
        broadcaster, tmp_path, monkeypatch, sent
    )
    chat_id = ChatId(agent_id)
    rebind = make_chat_rebind_record(
        agent_id=agent_id,
        phase=HandoffPhase.FAILED,
        target_account_id=second_account,
        error="mngr start exited with code 1",
    )
    try:
        store.write(
            ChatRecord(
                chat_id=chat_id,
                agents=(make_chat_agent_entry(1, agent_id, is_archived=False, account_id=first_account),),
                rebind=rebind,
            )
        )
        manager.refresh_chat_records()
        state = manager.get_handoff_state(chat_id)
        assert state is not None and state.kind is TransitionKind.REBIND and state.phase is HandoffPhase.FAILED
        assert state.target_label == "Anthropic 2 (Claude Code)"
        assert state.started_at == rebind.started_at
        snapshot = manager.get_chat_snapshot(agent_id)
        assert snapshot is not None and snapshot.status.value == "error"

        with pytest.raises(ChatConvergingError, match="cannot be called off"):
            manager.cancel_handoff(chat_id)
        assert manager.hold_send(chat_id, "m-2", "and this", HeldSendOrigin.CLIENT) is HandoffPhase.FAILED
        with pytest.raises(ChatConvergingError, match="switch to Anthropic 2 \\(Claude Code\\) failed; retry"):
            manager.stop_chat(chat_id)
        with pytest.raises(HandoffError, match="same harness and lane"):
            manager.retry_handoff(chat_id, _openai_account())

        assert manager.retry_handoff(chat_id, second_account) is HandoffPhase.RESTARTING
        wait_for(lambda: manager.get_handoff_state(chat_id) is None, timeout=15.0)
        # The agent is seeded running, so the retry stops it before relabelling and starting; both
        # held sends follow once it is back.
        assert [line.split(" ")[0] for line in argv_log.read_text().splitlines()] == ["stop", "label", "start"]
        assert sent == [(agent_id, "Carry on on the other account", "trigger-1"), (agent_id, "and this", "m-2")]
        assert store.read(chat_id) is None
    finally:
        manager.stop()


def test_a_failed_rebind_retries_on_its_lane_even_after_the_failed_target_was_signed_out(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The relabel runs before the start, so the agent's label names the failed target; deleting that account must
    not stop a retry on another account of the lane."""
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log, agent_id, first_account, second_account = _rebind_manager(
        broadcaster, tmp_path, monkeypatch, sent
    )
    chat_id = ChatId(agent_id)
    third_account = _anthropic_account()
    try:
        seed_agent_state(
            manager, agent_id, name="Chat-1", labels={"display_name": "Chat 1", "account": second_account}
        )
        store.write(
            ChatRecord(
                chat_id=chat_id,
                agents=(make_chat_agent_entry(1, agent_id, is_archived=False, account_id=first_account),),
                rebind=make_chat_rebind_record(
                    agent_id=agent_id,
                    phase=HandoffPhase.FAILED,
                    target_account_id=second_account,
                    error="mngr start exited with code 1",
                ),
            )
        )
        manager.refresh_chat_records()
        delete_account(second_account)
        set_mru(first_account)

        assert manager.retry_handoff(chat_id, third_account) is HandoffPhase.RESTARTING
        wait_for(lambda: manager.get_handoff_state(chat_id) is None, timeout=15.0)
        assert f"label {agent_id} --label account={third_account}" in argv_log.read_text().splitlines()
        snapshot = manager.get_chat_snapshot(agent_id)
        assert snapshot is not None and snapshot.active_agent.account_id == third_account
        assert sent == [(agent_id, "Carry on on the other account", "trigger-1")]
        # The retry launched on the account it named, which made that the most recently used one.
        assert read_index().mru == third_account
    finally:
        manager.stop()


def test_the_rebind_runners_record_callbacks_raise_its_own_cancelled_error(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner catches only ``RebindCancelledError`` as the quiet stop, so a record that no longer carries the
    rebind must reach it as that, from the held-send pop as much as from the record update."""
    sent: list[tuple[str, str, str]] = []
    manager, _store, _argv_log, agent_id, _first_account, _second_account = _rebind_manager(
        broadcaster, tmp_path, monkeypatch, sent
    )
    try:
        deps = manager._rebind_runner()._deps
        with pytest.raises(RebindCancelledError):
            deps.take_next_held_send(ChatId(agent_id), "rebind-gone")
        with pytest.raises(RebindCancelledError):
            deps.update_record(ChatId(agent_id), "rebind-gone", lambda record: record)
    finally:
        manager.stop()


@pytest.mark.parametrize(
    ("lifecycle", "activity", "is_turn_closing", "has_background_task", "expected"),
    [
        # The lifecycle alone can carry it: mngr reports RUNNING_BACKGROUND for every task kind
        # the harness names, while a marker exists only for the kinds this workspace records.
        ("RUNNING_BACKGROUND", ActivityState.IDLE, False, False, True),
        ("RUNNING_BACKGROUND", None, False, False, True),
        # A marker alone carries a detached runner, which the harness never reports.
        ("WAITING", ActivityState.IDLE, False, True, True),
        # The transcript tail and the closing turn cover a turn the lifecycle has not caught.
        ("WAITING", ActivityState.THINKING, False, False, True),
        ("WAITING", ActivityState.IDLE, True, False, True),
        # Nothing outstanding: the user is the next mover.
        ("WAITING", ActivityState.IDLE, False, False, False),
        ("STOPPED", None, False, False, False),
    ],
)
def test_busy_means_the_agent_will_resume_on_its_own(
    lifecycle: str,
    activity: ActivityState | None,
    is_turn_closing: bool,
    has_background_task: bool,
    expected: bool,
) -> None:
    assert (
        resolve_is_busy(
            activity_state=activity,
            is_turn_closing=is_turn_closing,
            lifecycle_state=lifecycle,
            has_background_task=has_background_task,
        )
        is expected
    )


@pytest.mark.parametrize(
    ("lifecycle", "activity", "is_permission_pending", "is_busy", "is_turn_closing", "expected"),
    [
        ("RUNNING", ActivityState.THINKING, False, True, False, ChatStatus.WORKING),
        ("RUNNING", ActivityState.TOOL_RUNNING, False, True, False, ChatStatus.WORKING),
        ("WAITING", ActivityState.COMPACTING, False, False, False, ChatStatus.WORKING),
        ("RUNNING", ActivityState.IDLE, False, False, False, ChatStatus.IDLE),
        ("WAITING", None, False, False, False, ChatStatus.IDLE),
        ("UNKNOWN", ActivityState.THINKING, False, True, False, ChatStatus.WORKING),
        ("RUNNING", ActivityState.THINKING, True, True, False, ChatStatus.ATTENTION),
        ("STOPPED", ActivityState.THINKING, True, True, False, ChatStatus.STOPPED),
        ("DONE", None, False, False, False, ChatStatus.STOPPED),
        # A pending background task: busy with no turn in flight.
        ("WAITING", ActivityState.IDLE, False, True, False, ChatStatus.BACKGROUND),
        ("WAITING", None, False, True, False, ChatStatus.BACKGROUND),
        # An agent carrying work past its turn reaches this rule as busy, and a live turn or a
        # permission prompt still outranks it.
        ("RUNNING_BACKGROUND", ActivityState.IDLE, False, True, False, ChatStatus.BACKGROUND),
        ("RUNNING_BACKGROUND", ActivityState.THINKING, False, True, False, ChatStatus.WORKING),
        ("RUNNING_BACKGROUND", ActivityState.IDLE, True, True, False, ChatStatus.ATTENTION),
        # A permission prompt outranks the wait, and a dead agent outranks everything.
        ("WAITING", ActivityState.IDLE, True, True, False, ChatStatus.ATTENTION),
        ("STOPPED", None, False, True, False, ChatStatus.STOPPED),
        # A closing turn is still the turn: it outranks the wait it may be recording, and is
        # outranked by a permission prompt and a dead agent.
        ("RUNNING", ActivityState.IDLE, False, True, True, ChatStatus.WORKING),
        ("RUNNING", ActivityState.IDLE, True, True, True, ChatStatus.ATTENTION),
        ("STOPPED", ActivityState.IDLE, False, True, True, ChatStatus.STOPPED),
    ],
)
def test_status_mapping_follows_the_chat_row(
    lifecycle: str,
    activity: ActivityState | None,
    is_permission_pending: bool,
    is_busy: bool,
    is_turn_closing: bool,
    expected: ChatStatus,
) -> None:
    assert (
        chat_status_for_agent(lifecycle, activity, is_permission_pending, is_busy, is_turn_closing, False) is expected
    )


@pytest.mark.parametrize("lifecycle", ["DONE", "WAITING", "STOPPED"])
def test_an_interrupted_turn_outranks_every_other_status(lifecycle: str) -> None:
    assert chat_status_for_agent(lifecycle, ActivityState.IDLE, True, True, False, True) is ChatStatus.INTERRUPTED


@pytest.mark.parametrize(
    (
        "lifecycle",
        "activity",
        "is_marker_present",
        "is_permission_pending",
        "is_connecting",
        "has_queued",
        "has_harness_task",
        "expected",
    ),
    [
        ("WAITING", ActivityState.IDLE, False, False, False, False, False, None),
        ("WAITING", None, False, False, False, False, False, None),
        # The transcript reads idle between an assistant message and its next tool call.
        ("RUNNING", ActivityState.IDLE, False, False, False, False, False, "working"),
        # A turn the observe-reported lifecycle has not caught up with yet.
        ("WAITING", ActivityState.IDLE, True, False, False, False, False, "working"),
        ("RUNNING_BACKGROUND", ActivityState.IDLE, True, False, False, False, False, "working"),
        ("RUNNING", ActivityState.TOOL_RUNNING, True, False, False, False, False, "working"),
        ("WAITING", ActivityState.COMPACTING, False, False, False, False, False, "working"),
        ("UNKNOWN", ActivityState.IDLE, False, False, False, False, False, "working"),
        ("WAITING", ActivityState.IDLE, True, True, False, False, False, "waiting on a dialog"),
        ("WAITING", ActivityState.IDLE, False, False, True, False, False, "receiving a message"),
        ("WAITING", ActivityState.IDLE, False, False, False, True, False, "holding queued messages"),
        # The harness's own background work, which a restart would end unreported: as the lifecycle reports it,
        # and as an older turn-end hook's chat, which reports WAITING, records it.
        ("RUNNING_BACKGROUND", ActivityState.IDLE, False, False, False, False, False, "waiting on background work"),
        ("WAITING", ActivityState.IDLE, False, False, False, False, True, "waiting on background work"),
    ],
)
def test_only_a_chat_whose_harness_ended_its_turn_is_free_to_restart(
    lifecycle: str,
    activity: ActivityState | None,
    is_marker_present: bool,
    is_permission_pending: bool,
    is_connecting: bool,
    has_queued: bool,
    has_harness_task: bool,
    expected: str | None,
) -> None:
    assert (
        restart_busy_reason(
            lifecycle, activity, is_marker_present, is_permission_pending, is_connecting, has_queued, has_harness_task
        )
        == expected
    )


def test_a_turn_the_lifecycle_has_not_caught_up_with_is_read_off_the_active_marker(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state_dir = tmp_path / "agents" / "agent-1"
    state_dir.mkdir(parents=True)
    _seed_agent(agent_manager, "agent-1", state="WAITING")
    agent_manager._ensure_activity_tracking("agent-1")
    assert agent_manager.restart_busy_reason_for_chat(ChatId("agent-1")) is None

    (state_dir / "active").touch()
    assert agent_manager.restart_busy_reason_for_chat(ChatId("agent-1")) == "working"


def test_only_a_harness_task_keeps_a_waiting_chat_from_its_restart_and_is_read_without_waiting_for_the_poller(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A ``run_in_background`` command a restart ends is reported by its runner, which outlives the restart; one
    of the harness's own tasks dies unreported. The check re-reads the markers, so a task recorded since the poller's
    last pass still counts."""
    manager, reader = _manager_reading_tasks(broadcaster, tmp_path)
    try:
        seed_agent_state(manager, "agent-1", name="Chat-1", state="WAITING", activity_state=ActivityState.IDLE)
        write_background_task_marker(reader, "agent-1", "runner-task", os.getpid())
        assert manager.restart_busy_reason_for_chat(ChatId("agent-1")) is None

        write_background_task_marker(reader, "agent-1", "claude-task", os.getpid(), harness="claude")
        assert manager.restart_busy_reason_for_chat(ChatId("agent-1")) == "waiting on background work"
    finally:
        manager.stop()


def _turn_in_flight(manager: AgentManager, tmp_path: Path, agent_id: str = "agent-1") -> Path:
    """A tracked claude agent mid-turn: a prompt it has not answered and its ``active`` marker down."""
    state_dir = tmp_path / "agents" / agent_id
    state_dir.mkdir(parents=True)
    _seed_agent(manager, agent_id, state="RUNNING")
    manager._ensure_activity_tracking(agent_id)
    manager.update_session_events(
        agent_id, [{"type": "user_message", "timestamp": "2026-11-19T00:00:00Z", "content": "go"}]
    )
    (state_dir / "active").touch()
    return state_dir


def _set_lifecycle(manager: AgentManager, state: str, agent_id: str = "agent-1") -> None:
    _seed_agent(manager, agent_id, state=state)
    manager._recompute_activity_state(agent_id, broadcast_on_change=False)


def _shown_status(manager: AgentManager, agent_id: str = "agent-1") -> ChatStatus:
    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    assert snapshot.active_agent.is_interrupted is (snapshot.status is ChatStatus.INTERRUPTED)
    return snapshot.status


def test_a_process_that_dies_mid_turn_reads_interrupted_until_a_message_reaches_it(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state_dir = _turn_in_flight(agent_manager, tmp_path)
    _set_lifecycle(agent_manager, "DONE")
    assert _shown_status(agent_manager) is ChatStatus.INTERRUPTED

    # The main chat's automatic wake brings the process back without the turn, clearing the marker at launch.
    (state_dir / "active").unlink()
    _set_lifecycle(agent_manager, "WAITING")
    assert _shown_status(agent_manager) is ChatStatus.INTERRUPTED

    agent_manager.clear_interrupted("agent-1")
    assert _shown_status(agent_manager) is ChatStatus.IDLE


def test_a_killed_process_whose_helper_outlives_it_in_the_pane_reads_interrupted(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    _turn_in_flight(agent_manager, tmp_path)
    _set_lifecycle(agent_manager, "REPLACED")
    assert _shown_status(agent_manager) is ChatStatus.INTERRUPTED


def test_a_transcript_ending_mid_turn_marks_a_dead_process_interrupted_without_a_marker(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state_dir = _turn_in_flight(agent_manager, tmp_path)
    (state_dir / "active").unlink()
    _set_lifecycle(agent_manager, "DONE")
    assert _shown_status(agent_manager) is ChatStatus.INTERRUPTED


def test_a_turn_an_earlier_process_abandoned_is_not_read_as_cut_off(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state_dir = _turn_in_flight(agent_manager, tmp_path)
    (state_dir / "active").unlink()
    marker = state_dir / "claude_process_started"
    marker.touch()
    tail_at = parse_iso_timestamp_to_epoch("2026-11-19T00:00:00Z")
    assert tail_at is not None
    os.utime(marker, (tail_at + 60, tail_at + 60))
    _set_lifecycle(agent_manager, "DONE")
    assert _shown_status(agent_manager) is ChatStatus.STOPPED


def test_a_process_that_exits_between_turns_is_only_stopped(agent_manager: AgentManager, tmp_path: Path) -> None:
    state_dir = _turn_in_flight(agent_manager, tmp_path)
    agent_manager.update_session_events(
        "agent-1", [{"type": "assistant_message", "timestamp": "2026-11-19T00:00:05Z", "text": "done"}]
    )
    (state_dir / "active").unlink()
    _set_lifecycle(agent_manager, "DONE")
    assert _shown_status(agent_manager) is ChatStatus.STOPPED


def test_a_deliberate_stop_mid_turn_is_only_stopped(agent_manager: AgentManager, tmp_path: Path) -> None:
    _turn_in_flight(agent_manager, tmp_path)
    _set_lifecycle(agent_manager, "STOPPED")
    assert _shown_status(agent_manager) is ChatStatus.STOPPED


def test_a_restart_the_chat_app_asked_for_is_not_an_interrupted_turn(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    _turn_in_flight(agent_manager, tmp_path)
    with agent_manager.letting_go_of_unrecorded_sends("agent-1"):
        _set_lifecycle(agent_manager, "DONE")
    assert _shown_status(agent_manager) is ChatStatus.STOPPED


def test_a_restart_that_settles_the_activity_forgets_the_interrupted_turn(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    state_dir = _turn_in_flight(agent_manager, tmp_path)
    _set_lifecycle(agent_manager, "DONE")
    (state_dir / "active").unlink()
    _seed_agent(agent_manager, "agent-1", state="WAITING")
    agent_manager.reset_activity_state("agent-1")
    assert _shown_status(agent_manager) is ChatStatus.IDLE


def test_a_send_waking_an_interrupted_agent_reads_as_connecting(agent_manager: AgentManager, tmp_path: Path) -> None:
    _turn_in_flight(agent_manager, tmp_path)
    _set_lifecycle(agent_manager, "DONE")
    with agent_manager.track_connecting_send("agent-1", "message-1", "Continue") as mark_connecting:
        mark_connecting(True)
        snapshot = agent_manager.get_chat_snapshot("agent-1")
        assert snapshot is not None
        assert snapshot.active_agent.is_connecting
        assert snapshot.active_agent.is_waking_up
        assert snapshot.status is ChatStatus.STOPPED


def _observe_lifecycle(
    manager: AgentManager, agent_id: MngrAgentId, state: AgentLifecycleState, create_time: datetime
) -> None:
    manager._handle_observe_event(
        make_agent_state_event(_agent_details("chat", agent_id=agent_id, state=state, create_time=create_time))
    )


def test_a_new_agent_read_dead_until_it_is_first_read_alive_is_never_listed_stopped(
    agent_manager: AgentManager,
) -> None:
    agent_id = MngrAgentId()
    created_at = datetime.now(timezone.utc)
    for state in (AgentLifecycleState.STOPPED, AgentLifecycleState.DONE, AgentLifecycleState.REPLACED):
        _observe_lifecycle(agent_manager, agent_id, state, created_at)
        listed = agent_manager.get_agent_info_by_id(str(agent_id))
        assert listed is not None and listed.state == "UNKNOWN"
        assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.IDLE
    _observe_lifecycle(agent_manager, agent_id, AgentLifecycleState.WAITING, created_at)
    assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.IDLE


def test_a_new_agent_still_read_dead_past_the_hold_is_listed_stopped(agent_manager: AgentManager) -> None:
    agent_id = MngrAgentId()
    created_at = datetime.now(timezone.utc) - UNSEEN_AGENT_DEAD_READING_HOLD - timedelta(seconds=1)
    _observe_lifecycle(agent_manager, agent_id, AgentLifecycleState.DONE, created_at)
    assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.STOPPED


def test_a_new_agent_read_alive_once_is_listed_stopped_as_soon_as_it_reads_dead(agent_manager: AgentManager) -> None:
    agent_id = MngrAgentId()
    created_at = datetime.now(timezone.utc)
    _observe_lifecycle(agent_manager, agent_id, AgentLifecycleState.WAITING, created_at)
    assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.IDLE
    _observe_lifecycle(agent_manager, agent_id, AgentLifecycleState.STOPPED, created_at)
    assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.STOPPED


def test_a_new_agents_first_turn_under_a_dead_reading_reads_working_until_the_hold_ends(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id = MngrAgentId()
    _turn_in_flight(agent_manager, tmp_path, str(agent_id))
    _observe_lifecycle(agent_manager, agent_id, AgentLifecycleState.DONE, datetime.now(timezone.utc))
    agent_manager._recompute_activity_state(str(agent_id), broadcast_on_change=False)
    assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.WORKING

    # The same reading once the agent is past the hold is a process that died in its first turn.
    long_ago = datetime.now(timezone.utc) - UNSEEN_AGENT_DEAD_READING_HOLD - timedelta(seconds=1)
    _observe_lifecycle(agent_manager, agent_id, AgentLifecycleState.DONE, long_ago)
    assert _shown_status(agent_manager, str(agent_id)) is ChatStatus.INTERRUPTED


def test_a_new_turn_forgets_the_interrupted_one(agent_manager: AgentManager, tmp_path: Path) -> None:
    state_dir = _turn_in_flight(agent_manager, tmp_path)
    _set_lifecycle(agent_manager, "DONE")
    (state_dir / "active").unlink()
    agent_manager.update_session_events(
        "agent-1", [{"type": "user_message", "timestamp": "2026-11-19T00:01:00Z", "content": "typed in the terminal"}]
    )
    (state_dir / "active").touch()
    _set_lifecycle(agent_manager, "RUNNING")
    assert _shown_status(agent_manager) is ChatStatus.WORKING


def test_a_chat_the_manager_cannot_read_is_never_free_to_restart(agent_manager: AgentManager) -> None:
    """An unattended restart needs positive evidence the turn has ended; not finding the chat is not that."""
    assert agent_manager.restart_busy_reason_for_chat(ChatId("agent-unknown")) == UNREADABLE_CHAT_BUSY_REASON


def test_mint_awaiting_chat_lists_a_provisional_chat_with_a_minted_name_and_no_seed(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    _tracked_chat(agent_manager, "agent-1", "Chat-1", display_name="Chat 1")
    q = broadcaster.register()

    minted = agent_manager.mint_awaiting_chat("acct-1")

    assert minted.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    assert minted.is_seeded is False
    assert minted.name == "Chat 2"
    assert minted.account_id == "acct-1"
    assert minted.message == ""
    assert agent_manager.get_provisional_chat(minted.chat_id) == minted
    assert agent_manager.knows_chat(minted.chat_id)
    raw = q.get_nowait()
    assert raw is not None
    broadcast = json.loads(raw)
    assert broadcast["type"] == "provisional_chat_created"
    assert broadcast["chat_id"] == minted.chat_id
    assert broadcast["phase"] == "awaiting_first_send"


def test_an_awaiting_chat_is_launched_by_its_first_message_under_its_own_id(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _seed_manager(broadcaster, tmp_path, mngr_binary=mngr_binary)
    try:
        (signed_in,) = read_index().accounts
        minted = manager.mint_awaiting_chat(signed_in.id)
        launched = manager.create_chat("", chat_id=minted.chat_id, account_id=signed_in.id, message="Let's go")
        wait_until_true(
            lambda: manager.get_provisional_chat(minted.chat_id) is None, 10, "the provisional chat's completion"
        )
    finally:
        manager.stop()

    assert launched.chat_id == minted.chat_id
    assert launched.display_name == minted.name
    (argv_line,) = argv_log.read_text().splitlines()
    argv = argv_line.split()
    assert f"--id {minted.chat_id}" in argv_line
    assert [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"] == ["chat"]
    assert "Let's" in argv_line and "/welcome" not in argv_line


def test_the_empty_list_chat_is_minted_once_and_handed_back_while_it_waits(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    q = broadcaster.register()

    first = agent_manager.awaiting_chat_for_empty_list()
    second = agent_manager.awaiting_chat_for_empty_list()

    assert first.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    assert first.account_id == ""
    assert second == first
    assert json.loads(q.get_nowait() or "")["chat_id"] == first.chat_id
    # The list follows, since the minted chat may have become the main chat; handing it back again sends nothing.
    assert json.loads(q.get_nowait() or "")["type"] == "chats_updated"
    assert q.empty()


def test_the_empty_list_chat_is_never_a_seeded_chat(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    manager, _store = _seed_manager(broadcaster, tmp_path)
    try:
        seeded = manager.seed_chat("Getting started", _seed_turns())

        empty_list_chat = manager.awaiting_chat_for_empty_list()
    finally:
        manager.stop()

    assert empty_list_chat.chat_id != seeded.chat_id
    assert empty_list_chat.is_seeded is False
    assert empty_list_chat.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND


def test_discarding_an_awaiting_chat_drops_it(agent_manager: AgentManager) -> None:
    minted = agent_manager.mint_awaiting_chat("")

    assert agent_manager.discard_provisional_chat(minted.chat_id) is True
    assert agent_manager.get_provisional_chat(minted.chat_id) is None
    assert agent_manager.knows_chat(minted.chat_id) is False


def test_a_chat_reads_as_connecting_while_any_of_its_sends_waits_on_the_agent(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(agent_manager, agent_id, name="connecting-agent")
    pushes = broadcaster.register()

    with agent_manager.track_connecting_send(agent_id, "m-1", "hello") as mark_first:
        mark_first(False)
        with agent_manager.track_connecting_send(agent_id, "m-2", "hello") as mark_second:
            mark_second(False)
            assert is_chat_connecting(agent_manager, agent_id)
        # The second send resolved; the first still waits on the agent.
        assert is_chat_connecting(agent_manager, agent_id)
    assert not is_chat_connecting(agent_manager, agent_id)

    # The page hears the change twice -- on, then off -- not once per mark.
    assert drain_is_connecting_pushes(pushes, agent_id) == [True, False]


def test_a_chat_reads_as_waking_up_while_a_send_starts_its_stopped_agent(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(agent_manager, agent_id, name="waking-agent", state="STOPPED")
    pushes = broadcaster.register()

    with agent_manager.track_connecting_send(agent_id, "m-1", "hello") as mark_connecting:
        mark_connecting(True)
        assert is_chat_waking_up(agent_manager, agent_id)
        # A retry that marks the send again, not knowing it started the agent, keeps it waking.
        mark_connecting(False)
        assert is_chat_waking_up(agent_manager, agent_id)
    assert not is_chat_connecting(agent_manager, agent_id)
    assert not is_chat_waking_up(agent_manager, agent_id)

    assert drain_connecting_pushes(pushes, agent_id) == [(True, True), (False, False)]


def test_a_send_waiting_on_a_starting_agent_reads_as_connecting_not_waking_up(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(agent_manager, agent_id, name="starting-agent")
    pushes = broadcaster.register()

    with agent_manager.track_connecting_send(agent_id, "m-1", "hello") as mark_connecting:
        mark_connecting(False)
        assert not is_chat_waking_up(agent_manager, agent_id)

    assert drain_connecting_pushes(pushes, agent_id) == [(True, False), (False, False)]


def test_stop_taking_back_a_waking_send_ends_the_waking_up(agent_manager: AgentManager) -> None:
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(agent_manager, agent_id, name="withdrawn-agent", state="STOPPED")

    with agent_manager.track_connecting_send(agent_id, "m-1", "hello") as mark_connecting:
        mark_connecting(True)
        agent_manager.withdraw_connecting_sends(agent_id)
        assert not is_chat_waking_up(agent_manager, agent_id)


def test_a_send_that_never_waits_on_the_agent_leaves_the_chat_alone(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster
) -> None:
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(agent_manager, agent_id, name="ready-agent")
    pushes = broadcaster.register()

    with agent_manager.track_connecting_send(agent_id, "m-1", "hello"):
        assert not is_chat_connecting(agent_manager, agent_id)

    assert drain_is_connecting_pushes(pushes, agent_id) == []


def test_a_send_that_fails_while_connecting_still_clears_the_mark(agent_manager: AgentManager) -> None:
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(agent_manager, agent_id, name="failing-agent")

    with pytest.raises(SendFailedError):
        with agent_manager.track_connecting_send(agent_id, "m-1", "hello") as mark_connecting:
            mark_connecting(False)
            raise SendFailedError("the agent is in shell mode")

    assert not is_chat_connecting(agent_manager, agent_id)


def _tracked_compaction_agent(
    manager: AgentManager, tmp_path: Path, harness: HarnessType = HarnessType.CLAUDE, state: str = "RUNNING"
) -> tuple[str, Path]:
    agent_id = f"agent-{uuid4().hex}"
    state_dir = tmp_path / "agents" / agent_id
    state_dir.mkdir(parents=True)
    _seed_agent(manager, agent_id, harness=harness, state=state)
    manager._ensure_activity_tracking(agent_id)
    return agent_id, state_dir


def _compacted_event(seconds_ago: float = 1.0) -> dict[str, Any]:
    return {
        "type": "user_message",
        "event_id": f"evt-{uuid4().hex}",
        "timestamp": utc_iso_seconds_ago(seconds_ago),
        "role": "system",
        "content": "Context was compacted",
        "display": DisplayKind.STATUS,
        "non_turn_tail": True,
    }


def _activity_of(manager: AgentManager, agent_id: str) -> ActivityState | None:
    with manager._lock:
        return manager._activity_state_by_agent.get(agent_id)


def _compaction_agent_info(manager: AgentManager, agent_id: str) -> AgentInfo:
    agent_info = manager.get_agent_info_by_id(agent_id)
    assert agent_info is not None
    return agent_info


def _log_lines_starting(records: list[str], prefix: str) -> list[str]:
    return [record for record in records if record.split(" ", 1)[1].startswith(prefix)]


def test_a_fresh_compacting_marker_wins_over_thinking_and_tool_running(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.update_session_events(agent_id, [{"type": "user_message", "content": "go"}])
    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING

    marker = write_compacting_marker(state_dir, "auto")
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    agent_manager.update_session_events(
        agent_id, [{"type": "assistant_message", "tool_calls": [{"tool_call_id": "call_c", "tool_name": "Bash"}]}]
    )
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    marker.unlink()
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    assert _activity_of(agent_manager, agent_id) == ActivityState.TOOL_RUNNING


def test_a_pending_compaction_request_shows_compacting_and_broadcasts_it(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    listener = broadcaster.register()

    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())

    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    latest = _last_chats_updated(_drain(listener))
    assert latest is not None
    assert latest["chats"][0]["active_agent"]["activity_state"] == "COMPACTING"
    assert latest["chats"][0]["status"] == ChatStatus.WORKING.value
    assert _log_lines_starting(loguru_records, f"autocompact: compaction pending agent={agent_id} cause=manual")


def test_a_repeated_compaction_request_refreshes_the_pending_entry_rather_than_adding_one(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    first_requested_at = time.monotonic() - 30.0
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, first_requested_at)

    second_requested_at = time.monotonic()
    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, second_requested_at)

    assert agent_manager._compaction_pending_by_agent == {agent_id: (second_requested_at, CompactionCause.MANUAL)}
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING


def test_an_expired_compaction_request_settles_to_the_previous_state(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.update_session_events(agent_id, [{"type": "user_message", "content": "go"}])

    agent_manager.note_compaction_requested(
        agent_id, CompactionCause.IDLE, time.monotonic() - PENDING_COMPACTION_TIMEOUT_SECONDS - 1
    )

    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING
    assert agent_id not in agent_manager._compaction_pending_by_agent
    assert len(_log_lines_starting(loguru_records, f"autocompact: compaction pending expired agent={agent_id}")) == 1


def test_the_session_sweep_recompute_expires_a_compaction_that_never_finished(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    # Time passes with no file change and no event; only the sweep's recompute notices.
    with agent_manager._lock:
        agent_manager._compaction_pending_by_agent[agent_id] = (
            time.monotonic() - PENDING_COMPACTION_TIMEOUT_SECONDS - 1,
            CompactionCause.IDLE,
        )
    agent_manager._recompute_compacting_agents()

    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


def test_a_stale_compacting_marker_is_ignored_and_logged_once(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.update_session_events(agent_id, [{"type": "user_message", "content": "go"}])
    write_compacting_marker(state_dir, "manual", started_seconds_ago=PENDING_COMPACTION_TIMEOUT_SECONDS + 60)

    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING
    stale_lines = _log_lines_starting(loguru_records, f"autocompact: stale compacting marker ignored agent={agent_id}")
    assert len(stale_lines) == 1


def test_a_compacting_marker_without_a_readable_time_counts_by_its_mtime(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    (state_dir / COMPACTING_MARKER_FILENAME).write_text(json.dumps({"trigger": "auto"}))

    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING


def test_a_dead_lifecycle_wins_over_a_compacting_marker(agent_manager: AgentManager, tmp_path: Path) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path, state="STOPPED")
    write_compacting_marker(state_dir, "auto")
    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())

    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


def test_a_compacted_event_ends_the_pending_compaction_and_carries_its_cause(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic() - 5.0)
    listener = broadcaster.register()
    event = _compacted_event()
    other_event = {"type": "assistant_message", "timestamp": utc_iso_seconds_ago(0.5), "tool_calls": []}

    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event, other_event])

    assert event["compaction_cause"] == "idle"
    assert "compaction_cause" not in other_event
    assert agent_id not in agent_manager._compaction_pending_by_agent
    assert agent_id not in agent_manager._compaction_cause_by_agent
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    latest = _last_chats_updated(_drain(listener))
    assert latest is not None
    assert latest["chats"][0]["active_agent"]["activity_state"] == "IDLE"
    assert _log_lines_starting(loguru_records, f"autocompact: compaction finished agent={agent_id} cause=idle")


def _snapshot_compaction_cause(manager: AgentManager, agent_id: str) -> CompactionCause | None:
    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    return snapshot.active_agent.compaction_cause


@pytest.mark.parametrize(
    ("marker_trigger", "pending_cause", "expected_cause"),
    [
        pytest.param("auto", None, CompactionCause.NATIVE, id="claude_auto_compaction"),
        pytest.param(None, CompactionCause.IDLE, CompactionCause.IDLE, id="sweep_request"),
        pytest.param(None, CompactionCause.MANUAL, CompactionCause.MANUAL, id="composer_compact"),
    ],
)
def test_the_chat_snapshot_names_the_cause_of_a_compaction_while_it_runs(
    agent_manager: AgentManager,
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    marker_trigger: str | None,
    pending_cause: CompactionCause | None,
    expected_cause: CompactionCause,
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    assert _snapshot_compaction_cause(agent_manager, agent_id) is None
    listener = broadcaster.register()

    if marker_trigger is not None:
        write_compacting_marker(state_dir, marker_trigger)
        agent_manager._recompute_activity_state(agent_id, broadcast_on_change=True)
    if pending_cause is not None:
        agent_manager.note_compaction_requested(agent_id, pending_cause, time.monotonic())

    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    assert _snapshot_compaction_cause(agent_manager, agent_id) is expected_cause
    assert agent_manager.get_chat_snapshots()[0].active_agent.compaction_cause is expected_cause
    latest = _last_chats_updated(_drain(listener))
    assert latest is not None
    assert latest["chats"][0]["active_agent"]["compaction_cause"] == expected_cause.value


def test_the_chat_snapshot_names_no_cause_once_the_compaction_stops_showing(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    marker = write_compacting_marker(state_dir, "auto")
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.NATIVE

    # The cause is kept for the compacted event still to come, but the chat is no longer compacting.
    marker.unlink()
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert agent_manager._compaction_cause_by_agent[agent_id] is CompactionCause.NATIVE
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    assert _snapshot_compaction_cause(agent_manager, agent_id) is None
    assert agent_manager.get_chat_snapshots()[0].active_agent.compaction_cause is None


def test_a_cause_that_changes_while_the_chat_compacts_is_broadcast(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())
    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.MANUAL
    listener = broadcaster.register()

    write_compacting_marker(state_dir, "auto")
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=True)

    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    latest = _last_chats_updated(_drain(listener))
    assert latest is not None
    assert latest["chats"][0]["active_agent"]["compaction_cause"] == CompactionCause.NATIVE.value


@pytest.mark.parametrize(
    ("marker_trigger", "pending_cause", "expected_cause"),
    [
        pytest.param("auto", None, "native", id="claude_auto_compaction"),
        pytest.param("manual", CompactionCause.IDLE, "idle", id="manual_with_a_sweep_record"),
        pytest.param("manual", None, "manual", id="manual_without_a_sweep_record"),
        pytest.param(None, None, "manual", id="missing_trigger"),
        pytest.param(None, CompactionCause.IDLE, "idle", id="missing_trigger_with_a_sweep_record"),
    ],
)
def test_the_compacted_event_names_the_cause_the_marker_and_the_chats_request_give(
    agent_manager: AgentManager,
    tmp_path: Path,
    marker_trigger: str | None,
    pending_cause: CompactionCause | None,
    expected_cause: str,
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    marker = write_compacting_marker(state_dir, marker_trigger, started_seconds_ago=3.0)
    if pending_cause is not None:
        agent_manager.note_compaction_requested(agent_id, pending_cause, time.monotonic() - 4.0)
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    # PostCompact removes the marker before the transcript's compacted event is parsed.
    marker.unlink()
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    event = _compacted_event()
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])

    assert event["compaction_cause"] == expected_cause


@pytest.mark.parametrize(
    ("record_trigger", "record_seconds_ago", "expected_cause"),
    [
        pytest.param("auto", 2.0, "native", id="recent_auto"),
        pytest.param("manual", 2.0, "manual", id="recent_manual"),
        pytest.param("unknown", 2.0, None, id="recent_unknown"),
        pytest.param("auto", 3600.0, None, id="an_hour_old"),
    ],
)
def test_a_compacted_event_the_chat_holds_no_cause_for_reads_last_compaction_json(
    agent_manager: AgentManager,
    tmp_path: Path,
    record_trigger: str,
    record_seconds_ago: float,
    expected_cause: str | None,
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    write_last_compaction_record(state_dir, record_trigger, ended_seconds_ago=record_seconds_ago)
    event = _compacted_event()

    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])

    assert "compaction_cause" in event
    assert event["compaction_cause"] == expected_cause


def test_a_compacted_event_older_than_the_request_does_not_end_it(agent_manager: AgentManager, tmp_path: Path) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())
    earlier_event = _compacted_event(seconds_ago=120.0)

    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [earlier_event])

    assert "compaction_cause" not in earlier_event
    assert agent_id in agent_manager._compaction_pending_by_agent
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING


def test_last_compaction_json_written_after_the_request_ends_it_before_the_event_lands(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic() - 10.0)
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    write_last_compaction_record(state_dir, "manual", ended_seconds_ago=0.0)
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    assert agent_id not in agent_manager._compaction_pending_by_agent
    # The cause survives until the compacted event arrives (in a chat nobody had open, later).
    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])
    assert event["compaction_cause"] == "idle"


def test_the_compacting_marker_poller_recomputes_when_the_marker_appears_and_goes(
    agent_manager: AgentManager, broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    codex_agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    # Only the harnesses whose tracker declares a marker are polled for one.
    assert set(agent_manager._list_compacting_marker_paths()) == {agent_id}
    assert codex_agent_id not in agent_manager._list_compacting_marker_paths()
    agent_manager._compacting_marker_poller.poll_once()
    listener = broadcaster.register()

    marker = write_compacting_marker(state_dir, "manual")
    agent_manager._compacting_marker_poller.poll_once()
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    appeared = _last_chats_updated(_drain(listener))
    assert appeared is not None
    activity_by_agent = {
        chat["active_agent"]["agent_id"]: chat["active_agent"]["activity_state"] for chat in appeared["chats"]
    }
    assert activity_by_agent[agent_id] == "COMPACTING"

    marker.unlink()
    agent_manager._compacting_marker_poller.poll_once()
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    assert _last_chats_updated(_drain(listener)) is not None


def test_an_interrupt_clears_the_compacting_marker_and_the_pending_request(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    marker = write_compacting_marker(state_dir, "manual")
    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    agent_info = _compaction_agent_info(agent_manager, agent_id)

    agent_manager.clear_compaction_after_interrupt(agent_info)

    assert not marker.exists()
    assert agent_id not in agent_manager._compaction_pending_by_agent
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    agent_manager.clear_compaction_after_interrupt(agent_info)
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    cleared_lines = _log_lines_starting(
        loguru_records, f"autocompact: compaction cleared by interrupt agent={agent_id}"
    )
    assert cleared_lines == [f"INFO autocompact: compaction cleared by interrupt agent={agent_id}"]
    # The cause survives: a compaction the interrupt came too late for still names it.
    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])
    assert event["compaction_cause"] == "manual"


def test_an_interrupt_that_cannot_remove_the_marker_still_clears_the_request(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())
    agent_info = _compaction_agent_info(agent_manager, agent_id)
    # A directory where the marker file should be: unlinking it fails with an OSError.
    blocked_state_dir = tmp_path / "blocked"
    (blocked_state_dir / COMPACTING_MARKER_FILENAME).mkdir(parents=True)

    agent_manager.clear_compaction_after_interrupt(
        agent_info.model_copy_update(to_update(agent_info.field_ref().agent_state_dir, blocked_state_dir))
    )

    assert agent_id not in agent_manager._compaction_pending_by_agent
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    assert any(record.startswith("WARNING Failed to remove the compacting marker") for record in loguru_records)


def test_a_compact_queued_behind_a_running_turn_shows_the_turn_until_it_ends(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.update_session_events(agent_id, [{"type": "user_message", "content": "go"}])
    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING

    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())
    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING
    agent_manager.update_session_events(
        agent_id, [{"type": "assistant_message", "tool_calls": [{"tool_call_id": "call_q", "tool_name": "Bash"}]}]
    )
    assert _activity_of(agent_manager, agent_id) == ActivityState.TOOL_RUNNING

    agent_manager.update_session_events(
        agent_id,
        [
            {"type": "tool_result", "tool_call_id": "call_q", "output": "ok"},
            {"type": "assistant_message", "text": "done", "tool_calls": []},
        ],
    )
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING


def test_a_codex_sweep_compaction_shows_compacting_through_the_turn_it_runs_as(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    agent_manager.note_sweep_compaction_requested(f"agent-{agent_id}")
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    agent_manager.update_session_events(
        agent_id, [{"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_STARTED.value}]
    )
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    agent_manager.stamp_compaction_events(
        _compaction_agent_info(agent_manager, agent_id), [_compacted_event(seconds_ago=0.0)]
    )
    agent_manager.update_session_events(
        agent_id, [{"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_COMPLETED.value}]
    )
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


@pytest.mark.parametrize("cause", [CompactionCause.IDLE, CompactionCause.MANUAL])
def test_a_codex_compaction_request_shows_compacting_with_its_cause_through_its_turn(
    agent_manager: AgentManager, tmp_path: Path, cause: CompactionCause
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    agent_manager.note_compaction_requested(agent_id, cause, time.monotonic())

    agent_manager.update_session_events(
        agent_id, [{"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_STARTED.value}]
    )
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    assert _snapshot_compaction_cause(agent_manager, agent_id) is cause

    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])
    agent_manager.update_session_events(
        agent_id, [{"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_COMPLETED.value}]
    )
    assert event["compaction_cause"] == cause.value
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


def _user_turn(seconds_ago: float) -> dict[str, Any]:
    return {
        "type": "user_message",
        "event_id": f"evt-{uuid4().hex}",
        "timestamp": utc_iso_seconds_ago(seconds_ago),
        "content": "go",
    }


@pytest.mark.parametrize("cause", [CompactionCause.IDLE, CompactionCause.MANUAL])
def test_a_pi_compaction_request_does_not_show_over_a_turn_already_running(
    agent_manager: AgentManager, tmp_path: Path, cause: CompactionCause
) -> None:
    """pi compacts outside any turn, so a running turn is never its compaction."""
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.PI_CODING)
    agent_manager.update_session_events(agent_id, [_user_turn(seconds_ago=30.0)])
    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING

    agent_manager.note_compaction_requested(agent_id, cause, time.monotonic())

    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING
    assert agent_id in agent_manager._compaction_pending_by_agent


@pytest.mark.parametrize(
    ("harness", "is_ended"),
    [
        pytest.param(HarnessType.PI_CODING, True, id="pi"),
        pytest.param(HarnessType.CODEX, False, id="codex_whose_compaction_is_a_turn"),
        pytest.param(HarnessType.CLAUDE, False, id="claude_whose_marker_tracks_its_compaction"),
    ],
)
def test_a_user_turn_after_a_compaction_request_ends_it_only_on_a_harness_compacting_outside_turns_unmarked(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str], harness: HarnessType, is_ended: bool
) -> None:
    """pi runs no turn while it compacts, so a turn after the request means its compaction is over or was refused."""
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=harness)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic() - 1.0)
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING

    agent_manager.update_session_events(agent_id, [_user_turn(seconds_ago=0.0)])

    assert (agent_id not in agent_manager._compaction_pending_by_agent) is is_ended
    ended_lines = _log_lines_starting(
        loguru_records, f"autocompact: compaction pending ended by a turn agent={agent_id}"
    )
    assert ended_lines == (
        [f"INFO autocompact: compaction pending ended by a turn agent={agent_id} cause=manual"] if is_ended else []
    )


def test_a_pi_compaction_request_ended_by_a_turn_does_not_come_back_once_the_turn_ends(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.PI_CODING)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic() - 1.0)
    agent_manager.update_session_events(agent_id, [_user_turn(seconds_ago=0.0)])
    assert _activity_of(agent_manager, agent_id) == ActivityState.THINKING

    agent_manager.update_session_events(agent_id, [{"type": "assistant_message", "text": "done", "tool_calls": []}])

    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE
    assert _snapshot_compaction_cause(agent_manager, agent_id) is None


def test_a_pi_compact_requested_from_the_composer_shows_compacting_as_requested_until_its_compacted_event(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """pi compacts outside a turn, and its compaction record is the only completion it reports."""
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.PI_CODING)

    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.MANUAL

    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])
    assert event["compaction_cause"] == "manual"
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


def test_a_compaction_request_is_recorded_beside_the_marker(agent_manager: AgentManager, tmp_path: Path) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    before = time.time()

    agent_manager.note_sweep_compaction_requested(f"agent-{agent_id}")

    request = read_compaction_request(state_dir / COMPACTION_REQUEST_FILENAME, time.time())
    assert request is not None
    assert request.cause == CompactionCause.IDLE
    assert request.requested_at < before


def test_a_compaction_request_for_an_agent_without_a_local_state_dir_is_pending_but_not_recorded(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """An agent on another host has no state dir here, and nothing local would read the record."""
    agent_id = f"agent-{uuid4().hex}"
    _seed_agent(agent_manager, agent_id)
    agent_manager._ensure_activity_tracking(agent_id)
    state_dir = tmp_path / "agents" / agent_id

    agent_manager.note_compaction_requested(agent_id, CompactionCause.MANUAL, time.monotonic())

    assert agent_manager._compaction_pending_by_agent[agent_id][1] == CompactionCause.MANUAL
    assert not state_dir.exists()


def test_a_compaction_request_that_cannot_be_recorded_is_still_pending_and_warned_about(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    # A directory where the record should be: replacing it with the file fails with an OSError.
    (state_dir / COMPACTION_REQUEST_FILENAME).mkdir()

    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())

    assert agent_manager._compaction_pending_by_agent[agent_id][1] == CompactionCause.IDLE
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING
    assert any(
        record.startswith("WARNING Failed to record the compaction request of agent") for record in loguru_records
    )
    assert [path for path in state_dir.iterdir() if path.name != COMPACTION_REQUEST_FILENAME] == []


def test_a_sweep_compaction_stamped_after_the_managers_memory_is_gone_still_reads_idle(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    first_manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    agent_id, state_dir = _tracked_compaction_agent(first_manager, tmp_path)
    first_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic() - 20.0)
    # The sweep sends /compact as a manual command, so mngr's record says manual.
    write_last_compaction_record(state_dir, "manual", ended_seconds_ago=2.0)

    # The chat app restarted: a new manager, which never saw the request, reads the event.
    second_manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats")
    _seed_agent(second_manager, agent_id, harness=HarnessType.CLAUDE, state="RUNNING")
    second_manager._ensure_activity_tracking(agent_id)
    event = _compacted_event(seconds_ago=1.0)
    second_manager.stamp_compaction_events(_compaction_agent_info(second_manager, agent_id), [event])

    assert event["compaction_cause"] == "idle"


def test_a_compaction_request_from_before_the_window_does_not_name_a_later_compaction(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    write_compaction_request(
        state_dir / COMPACTION_REQUEST_FILENAME,
        CompactionCause.IDLE,
        time.time() - PENDING_COMPACTION_TIMEOUT_SECONDS - 60,
    )
    write_last_compaction_record(state_dir, "manual", ended_seconds_ago=2.0)
    event = _compacted_event(seconds_ago=1.0)

    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])

    assert event["compaction_cause"] == "manual"


def test_a_compact_typed_in_the_terminal_reads_manual_and_logs_no_finish(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    write_last_compaction_record(state_dir, "manual", ended_seconds_ago=2.0)
    event = _compacted_event(seconds_ago=1.0)

    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])

    assert not (state_dir / COMPACTION_REQUEST_FILENAME).exists()
    assert event["compaction_cause"] == "manual"
    # The chat held nothing to end, so there is no finish to log (a re-read of an old pill).
    assert _log_lines_starting(loguru_records, "autocompact: compaction finished") == []


def test_an_unwatched_agents_request_expires_after_the_shorter_timeout(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    requested_at = time.monotonic() - UNWATCHED_PENDING_COMPACTION_TIMEOUT_SECONDS - 1

    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, requested_at)
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE

    # The same request on an agent a session watcher reads keeps showing, until the longer timeout.
    agent_manager.set_session_watcher_check(lambda watched_agent_id: watched_agent_id == agent_id)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, requested_at)
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING


def test_is_compaction_in_flight_reads_a_fresh_marker_or_a_live_request(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_info = _compaction_agent_info(agent_manager, agent_id)
    assert not agent_manager.is_compaction_in_flight(agent_info)

    stale_marker = write_compacting_marker(
        state_dir, "manual", started_seconds_ago=PENDING_COMPACTION_TIMEOUT_SECONDS + 5
    )
    assert not agent_manager.is_compaction_in_flight(agent_info)

    stale_marker.unlink()
    write_compacting_marker(state_dir, "manual")
    assert agent_manager.is_compaction_in_flight(agent_info)

    (state_dir / COMPACTING_MARKER_FILENAME).unlink()
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())
    assert agent_manager.is_compaction_in_flight(agent_info)


def test_a_new_stale_marker_after_an_earlier_one_is_logged_again(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    write_compacting_marker(state_dir, "manual", started_seconds_ago=PENDING_COMPACTION_TIMEOUT_SECONDS + 60)
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    write_compacting_marker(state_dir, "manual", started_seconds_ago=PENDING_COMPACTION_TIMEOUT_SECONDS + 30)
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    stale_lines = _log_lines_starting(loguru_records, f"autocompact: stale compacting marker ignored agent={agent_id}")
    assert len(stale_lines) == 2


def test_a_compacting_marker_dated_in_the_future_goes_stale_by_its_file_time(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    marker = write_compacting_marker(state_dir, "manual", started_seconds_ago=-3600.0)
    # The file was written long ago; only the time recorded in it is skewed into the future.
    written_at = time.time() - PENDING_COMPACTION_TIMEOUT_SECONDS - 60
    os.utime(marker, (written_at, written_at))

    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


class _SweepFailureError(Exception):
    """The error a test session raises from its live-backend connect."""


class _FailingConnectSession(FileHarnessSession):
    def ensure_live(self) -> None:
        raise _SweepFailureError("connect failed")


def test_a_failing_session_sweep_pass_does_not_stop_later_passes(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_compaction_requested(agent_id, CompactionCause.IDLE, time.monotonic())
    real_session = agent_manager._session_by_agent[agent_id]

    with agent_manager._lock:
        agent_manager._session_by_agent[agent_id] = _FailingConnectSession.build(real_session._deps)
    agent_manager._sweep_sessions_once()
    assert any(record.startswith("ERROR The agent session sweep failed") for record in loguru_records)

    # The next pass runs, and its recompute settles a compaction that outlived the timeout.
    with agent_manager._lock:
        agent_manager._session_by_agent[agent_id] = real_session
        agent_manager._compaction_pending_by_agent[agent_id] = (
            time.monotonic() - PENDING_COMPACTION_TIMEOUT_SECONDS - 1,
            CompactionCause.IDLE,
        )
    agent_manager._sweep_sessions_once()
    assert _activity_of(agent_manager, agent_id) == ActivityState.IDLE


def test_a_request_past_its_timeout_keeps_its_cause_while_a_fresh_marker_shows_its_compaction_running(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    write_compacting_marker(state_dir, "manual", started_seconds_ago=10.0)

    agent_manager.note_compaction_requested(
        agent_id, CompactionCause.IDLE, time.monotonic() - PENDING_COMPACTION_TIMEOUT_SECONDS - 100
    )
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.IDLE
    assert agent_id in agent_manager._compaction_pending_by_agent


@pytest.mark.parametrize(
    ("last_shown_seconds_ago", "expected_cause"),
    [
        pytest.param(5.0, "idle", id="shown_recently"),
        pytest.param(PENDING_COMPACTION_TIMEOUT_SECONDS + 1, None, id="shown_long_ago"),
    ],
)
def test_a_remembered_cause_labels_a_compaction_only_if_it_was_shown_recently(
    agent_manager: AgentManager, tmp_path: Path, last_shown_seconds_ago: float, expected_cause: str | None
) -> None:
    """An interrupt that cancelled a compaction leaves its cause behind, with no compacted event to consume it."""
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    with agent_manager._lock:
        agent_manager._compaction_cause_by_agent[agent_id] = CompactionCause.IDLE
        agent_manager._compaction_cause_seen_at_by_agent[agent_id] = time.monotonic() - last_shown_seconds_ago

    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])

    assert event["compaction_cause"] == expected_cause


def test_a_compaction_starting_before_the_sweep_reports_it_reads_idle_not_manual(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """The sweep's pasted /compact makes the marker say manual before the plugin call returns."""
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_sweep_started([f"agent-{agent_id}"])

    marker = write_compacting_marker(state_dir, "manual")
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.IDLE

    agent_manager.note_sweep_compaction_requested(f"agent-{agent_id}")
    agent_manager.note_sweep_finished()
    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.IDLE

    marker.unlink()
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)
    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])
    assert event["compaction_cause"] == "idle"


def test_a_marker_of_a_sweep_candidate_the_sweep_did_not_compact_reads_manual_once_it_returns(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, state_dir = _tracked_compaction_agent(agent_manager, tmp_path)
    agent_manager.note_sweep_started([f"agent-{agent_id}"])
    write_compacting_marker(state_dir, "manual")

    agent_manager.note_sweep_finished()
    agent_manager._recompute_activity_state(agent_id, broadcast_on_change=False)

    assert _snapshot_compaction_cause(agent_manager, agent_id) is CompactionCause.MANUAL


def test_a_sweep_request_is_dated_from_the_sweep_start(agent_manager: AgentManager, tmp_path: Path) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    before_sweep = time.monotonic()
    agent_manager.note_sweep_started([f"agent-{agent_id}"])
    after_sweep_start = time.monotonic()

    agent_manager.note_sweep_compaction_requested(f"agent-{agent_id}")

    requested_at, cause = agent_manager._compaction_pending_by_agent[agent_id]
    assert before_sweep <= requested_at <= after_sweep_start
    assert cause == CompactionCause.IDLE


def test_a_sweep_compaction_that_finished_before_the_sweep_reported_it_is_not_shown_again(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    """A Codex compaction can land while a slow send of another agent holds up the plugin call."""
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path, harness=HarnessType.CODEX)
    agent_manager.note_sweep_started([f"agent-{agent_id}"])
    event = _compacted_event(seconds_ago=0.0)
    agent_manager.stamp_compaction_events(_compaction_agent_info(agent_manager, agent_id), [event])

    agent_manager.note_sweep_compaction_requested(f"agent-{agent_id}")
    agent_manager.note_sweep_finished()

    assert event["compaction_cause"] == "idle"
    assert agent_id not in agent_manager._compaction_pending_by_agent
    assert _activity_of(agent_manager, agent_id) != ActivityState.COMPACTING


def test_the_sweep_callback_maps_the_agent_name_to_its_id_and_marks_the_compaction_idle(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    agent_id, _ = _tracked_compaction_agent(agent_manager, tmp_path)
    assert agent_manager._autocompactor._on_compaction_requested == agent_manager.note_sweep_compaction_requested
    assert agent_manager._autocompactor._on_sweep_started == agent_manager.note_sweep_started
    assert agent_manager._autocompactor._on_sweep_finished == agent_manager.note_sweep_finished

    agent_manager.note_sweep_compaction_requested(f"agent-{agent_id}")
    agent_manager.note_sweep_compaction_requested("a-chat-destroyed-since-the-sweep-listed-it")

    assert set(agent_manager._compaction_pending_by_agent) == {agent_id}
    requested_at, cause = agent_manager._compaction_pending_by_agent[agent_id]
    assert cause == CompactionCause.IDLE
    assert requested_at < time.monotonic()
    assert _activity_of(agent_manager, agent_id) == ActivityState.COMPACTING


def test_a_message_sent_again_shows_on_its_chat_until_the_next_send_closes_its_fold(
    broadcaster: WebSocketBroadcaster,
) -> None:
    manager = AgentManager.build(broadcaster)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Chat")

    manager.note_resent_send(agent_id, "hello", manager.note_send_begun(agent_id))
    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    assert [(send.text, send.closed_at) for send in snapshot.resent_sends] == [("hello", None)]

    manager.note_send_begun(agent_id)
    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    assert all(send.closed_at is not None for send in snapshot.resent_sends)


def test_a_chat_keeps_only_its_latest_messages_sent_again(broadcaster: WebSocketBroadcaster) -> None:
    manager = AgentManager.build(broadcaster)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Chat")

    for count in range(25):
        manager.note_resent_send(agent_id, f"message {count}", 0.0)

    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    assert [send.text for send in snapshot.resent_sends] == [f"message {count}" for count in range(5, 25)]


def test_removing_a_chats_agent_forgets_its_messages_sent_again(broadcaster: WebSocketBroadcaster) -> None:
    manager = AgentManager.build(broadcaster)
    agent_id = f"agent-{uuid4().hex}"
    seed_agent_state(manager, agent_id, name="Chat")
    manager.note_resent_send(agent_id, "hello", 0.0)

    manager.remove_agent(agent_id)

    seed_agent_state(manager, agent_id, name="Chat")
    snapshot = manager.get_chat_snapshot(agent_id)
    assert snapshot is not None
    assert snapshot.resent_sends == ()


# Rooms (the multiplayer spec, section 7.3): a chat whose agent is the room's reader.


def test_a_rooms_snapshot_names_no_account_whatever_its_labels_say(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The workspace's create defaults stamp the default account's label onto every create, a room's included;
    the snapshot never surfaces it, so a room's page reads "Chat room" rather than the account's provider."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    try:
        seed_agent_state(
            manager,
            f"agent-{uuid4().hex}",
            name="Attic",
            harness=HarnessType.ROOM,
            labels={"account": f"acct-{uuid4().hex}"},
        )
        manager.note_agent_list_known()
        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.kind is ChatKind.ROOM
        assert snapshot.active_agent.account_id is None
    finally:
        manager.stop()


def _rooms_and_main(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> tuple[AgentManager, ChatId, ChatId, ChatId]:
    """A manager listing the main chat and two rooms; the rooms wait on nothing yet."""
    manager = AgentManager.build(broadcaster, messenger=RecordingMngrMessenger(), chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    main, lounge, attic = (ChatId(f"agent-{uuid4().hex}") for _ in range(3))
    seed_agent_state(manager, str(main), name="Main", labels={"display_name": "Main"})
    seed_agent_state(manager, str(lounge), name="Lounge", harness=HarnessType.ROOM, labels={"display_name": "Lounge"})
    seed_agent_state(manager, str(attic), name="Attic", harness=HarnessType.ROOM, labels={"display_name": "Attic"})
    return manager, main, lounge, attic


def _awaiting(manager: AgentManager, chat_id: ChatId) -> tuple[ChatId, ...]:
    snapshot = manager.get_chat_snapshot(str(chat_id))
    assert snapshot is not None
    return snapshot.awaiting_chat_ids


def test_a_rooms_wait_on_a_chat_is_dropped_once_it_is_older_than_the_timeout(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """An agent that never posts back must not leave the room's row working for good (the multiplayer spec,
    section 7.4): the chat-list recompute drops a wait older than the timeout and keeps a younger one, and a chat
    asked again waits afresh from that ask."""
    manager, main, lounge, _attic = _rooms_and_main(broadcaster, tmp_path)

    def age_the_wait() -> None:
        with manager._lock:
            manager._awaiting_by_chat[lounge] = (
                _AwaitedChat(chat_id=main, since=time.monotonic() - AWAITING_CHAT_TIMEOUT_SECONDS - 1.0),
            )

    try:
        manager.note_chat_awaiting(lounge, main)
        assert _awaiting(manager, lounge) == (main,)
        age_the_wait()
        manager.note_chat_awaiting(lounge, main)
        assert _awaiting(manager, lounge) == (main,)

        age_the_wait()
        assert _awaiting(manager, lounge) == ()
        assert lounge not in manager._awaiting_by_chat
    finally:
        manager.stop()


def test_a_destroyed_chat_is_dropped_from_every_rooms_waits_and_a_destroyed_rooms_waits_go_with_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, main, lounge, attic = _rooms_and_main(broadcaster, tmp_path)
    try:
        manager.note_chat_awaiting(lounge, main)
        manager.note_chat_awaiting(lounge, attic)
        manager.note_chat_awaiting(attic, main)
        assert (_awaiting(manager, lounge), _awaiting(manager, attic)) == ((main, attic), (main,))

        manager.remove_agent(str(attic))
        assert _awaiting(manager, lounge) == (main,)
        assert attic not in manager._awaiting_by_chat

        manager.remove_agent(str(main))
        assert _awaiting(manager, lounge) == ()
    finally:
        manager.stop()


def test_a_rooms_create_argv_names_the_room_type_starts_it_on_boot_and_stacks_no_role_template() -> None:
    # The fast template a chat in fast mode stacks is an AI agent's too, so the one builder drops it for a room.
    argv = _chat_create_argv(harness=HarnessType.ROOM, extra_role_templates=(FAST_ROLE_TEMPLATE,))
    assert argv[argv.index("--type") + 1] == HarnessType.ROOM
    assert "--start-on-boot" in argv and "--template" not in argv
    assert_mngr_argv_valid(argv)


@pytest.mark.parametrize("create_template", list(CreateTemplate))
def test_a_rooms_create_argv_is_the_same_whatever_create_template_it_is_given(create_template: CreateTemplate) -> None:
    room = _chat_create_argv(harness=HarnessType.ROOM)
    assert _chat_create_argv(harness=HarnessType.ROOM, create_template=create_template) == room


def test_a_rooms_create_argv_clears_the_create_defaults_account_label_and_environment() -> None:
    """A room runs on no account (the multiplayer spec, section 7.3): its create clears the label and the
    environment the workspace's create defaults would stamp on it, and an agent chat's create carries no clear."""
    room_argv = _chat_create_argv(harness=HarnessType.ROOM)
    agent_argv = _chat_create_argv(harness=HarnessType.CLAUDE)
    assert " ".join(ROOM_CREATE_SETTINGS) in " ".join(room_argv)
    assert ROOM_CREATE_SETTINGS == ("-S", "commands.create.label=", "-S", "commands.create.env=")
    assert "commands.create.label=" not in agent_argv and "commands.create.env=" not in agent_argv
    assert_mngr_argv_valid(room_argv)


def test_only_a_rooms_create_carries_the_no_account_mark_and_the_narrowing_opt_in_in_its_environment() -> None:
    assert create_command_env(HarnessType.ROOM, {"PATH": "/bin"}) == {
        "PATH": "/bin",
        CREATE_WITHOUT_ACCOUNT_ENV: "1",
        ALLOW_SETTINGS_NARROWING_ENV: "true",
    }
    assert create_command_env(HarnessType.CLAUDE, {"PATH": "/bin"}) == {"PATH": "/bin"}


def test_account_id_of_answers_none_for_a_room_whatever_its_labels_say() -> None:
    """Every reader of the ``account`` label goes through one helper: a room created before its create cleared the
    create defaults still carries the default account's label, and must never answer to it."""
    assert account_id_of(HarnessType.ROOM, {"account": "acct-stamped-7731"}) is None
    assert account_id_of(HarnessType.CLAUDE, {"account": "acct-stamped-7731"}) == "acct-stamped-7731"
    assert account_id_of(HarnessType.CLAUDE, {"account": " acct-padded-7732 "}) == "acct-padded-7732"
    assert account_id_of(HarnessType.CLAUDE, {"account": ""}) is None
    assert account_id_of(HarnessType.CODEX, {}) is None


def test_a_switch_to_a_room_is_a_fresh_start_handoff_to_the_room_harness_on_no_account(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    first = f"agent-{uuid4().hex}"
    seed_agent_state(manager, first, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    try:
        kind, phase, _block = manager.begin_switch(
            ChatId(first), "", "", "m-1", HeldSendOrigin.CLIENT, kind=ChatKind.ROOM
        )
        assert (kind, phase) == (TransitionKind.HANDOFF, HandoffPhase.SUMMARIZING)

        record = _wait_until_settled(store, ChatId(first))
        assert [entry.harness for entry in record.agents] == [HarnessType.CLAUDE, HarnessType.ROOM]
        assert (record.agents[1].account_id, record.agents[1].lane, record.agents[1].is_fresh_start) == ("", "", True)
        (snapshot,) = manager.get_chat_snapshots()
        assert snapshot.kind is ChatKind.ROOM and snapshot.active_agent.account_id is None
        # The room is created on no account and asked for no summary: the chat keeps its history as segments.
        create_line = next(line for line in argv_log.read_text().splitlines() if line.startswith("create "))
        assert "--type room" in create_line and "--start-on-boot" in create_line and "account=" not in create_line
        # The create guard lets a room's create through on no account only with this mark in its environment.
        assert create_line.endswith(f" {CREATE_WITHOUT_ACCOUNT_ENV}=1")
        assert sent == []
    finally:
        manager.stop()


def test_a_switch_into_a_room_off_an_agent_of_a_recurrence_creates_the_room_in_the_same_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A room's create takes no template and clears the create defaults' labels and environment, and its reader is
    still an agent of the recurrence, by its labels and its variable."""
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, [])
    first = f"agent-{uuid4().hex}"
    recurrence_id = f"recurrence-agent-{uuid4().hex}"
    seed_agent_state(
        manager,
        first,
        name="Chat-1",
        labels={
            "display_name": "Chat 1",
            "account": "acct-anthropic",
            RECURRENCE_ID_LABEL_KEY: recurrence_id,
            RECURRENCE_SEQ_LABEL_KEY: "2",
        },
    )
    try:
        manager.begin_switch(ChatId(first), "", "", "m-1", HeldSendOrigin.CLIENT, kind=ChatKind.ROOM)
        record = _wait_until_settled(store, ChatId(first))
        room = manager.get_agent_by_id(record.agents[1].agent_id)
    finally:
        manager.stop()

    create_line = next(line for line in argv_log.read_text().splitlines() if line.startswith("create "))
    assert "--type room" in create_line
    assert f"--label recurrence_id={recurrence_id}" in create_line
    assert "--label recurrence_seq=2" in create_line
    assert f"--env MINDS_RECURRENCE_ID={recurrence_id}" in create_line
    assert room is not None and room.labels[RECURRENCE_ID_LABEL_KEY] == recurrence_id
    assert room.labels[RECURRENCE_SEQ_LABEL_KEY] == "2"


def test_a_chat_that_is_a_room_already_is_not_switched_to_a_room_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    manager, _store, _argv_log = _handoff_manager(broadcaster, tmp_path, [])
    room = f"agent-{uuid4().hex}"
    seed_agent_state(manager, room, name="Lounge", harness=HarnessType.ROOM, labels={"display_name": "Lounge"})
    try:
        with pytest.raises(HandoffError, match="is a room already"):
            manager.begin_switch(ChatId(room), "", "", "m-1", HeldSendOrigin.CLIENT, kind=ChatKind.ROOM)
        with pytest.raises(HandoffError, match="names no account"):
            manager.begin_switch(ChatId(room), _openai_account(), "", "m-1", HeldSendOrigin.CLIENT, kind=ChatKind.ROOM)
    finally:
        manager.stop()


def test_a_switch_to_a_room_names_no_model(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    """A pick beside a room would only fail the switch at its model step, after the room was made: refused first."""
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, [])
    chat = f"agent-{uuid4().hex}"
    seed_agent_state(manager, chat, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-anthropic"})
    try:
        with pytest.raises(HandoffError, match="names no model"):
            manager.begin_switch(
                ChatId(chat),
                "",
                "",
                "m-1",
                HeldSendOrigin.CLIENT,
                model_pick=ModelPick(model_id="opus"),
                kind=ChatKind.ROOM,
            )
        assert store.read(ChatId(chat)) is None
    finally:
        manager.stop()


def test_the_main_chat_switches_to_a_room_like_any_chat(broadcaster: WebSocketBroadcaster, tmp_path: Path) -> None:
    """The main chat may become a room (spec section 7.6); it stays the main chat through the switch."""
    manager, store, _argv_log = _handoff_manager(broadcaster, tmp_path, [])
    main = f"agent-{uuid4().hex}"
    seed_agent_state(manager, main, name="Main", labels={"display_name": "Main", "account": "acct-anthropic"})
    manager.note_agent_list_known()
    assert manager.make_main_chat(ChatId(main))
    try:
        kind, phase, _block = manager.begin_switch(
            ChatId(main), "", "", "m-1", HeldSendOrigin.CLIENT, kind=ChatKind.ROOM
        )
        assert (kind, phase) == (TransitionKind.HANDOFF, HandoffPhase.SUMMARIZING)

        record = _wait_until_settled(store, ChatId(main))
        assert record.agents[-1].harness is HarnessType.ROOM
        assert manager.get_main_chat_id() == ChatId(main)
    finally:
        manager.stop()


def test_the_seeded_main_chat_launches_as_a_room_like_any_awaiting_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chooser's room pick goes through for the seeded main chat (spec section 7.6); it stays the main chat."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    try:
        seeded = manager.seed_chat("Main", (SeedTurn(role=SeedRole.ASSISTANT, text="Welcome."),))
        assert manager.make_main_chat(ChatId(seeded.chat_id))
        manager.create_chat("", chat_id=seeded.chat_id, kind=ChatKind.ROOM)
        wait_until_true(
            lambda: manager.get_provisional_chat(seeded.chat_id) is None, 10, "the provisional chat's completion"
        )
        assert manager.get_main_chat_id() == ChatId(seeded.chat_id)
    finally:
        manager.stop()

    create_line = next(line for line in argv_log.read_text().splitlines() if line.startswith("create "))
    argv = create_line.split()
    assert argv[argv.index("--type") + 1] == HarnessType.ROOM


def test_a_switch_off_a_room_takes_the_rooms_transcript_as_its_summary(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    sent: list[tuple[str, str, str]] = []
    manager, store, argv_log = _handoff_manager(broadcaster, tmp_path, sent)
    room = f"agent-{uuid4().hex}"
    account = _openai_account()
    # The room wears the target account's own label (the workspace's create defaults stamp it onto every
    # create), but it runs on no account, so the switch is not refused as the chat's own account.
    seed_agent_state(
        manager,
        room,
        name="Lounge",
        harness=HarnessType.ROOM,
        labels={"display_name": "Lounge", "account": account},
    )
    try:
        kind, _phase, _block = manager.begin_switch(ChatId(room), account, "Carry on", "m-1", HeldSendOrigin.CLIENT)
        assert kind is TransitionKind.HANDOFF

        record = _wait_until_settled(store, ChatId(room))
        assert [entry.harness for entry in record.agents] == [HarnessType.ROOM, HarnessType.CODEX]
        # Nobody was asked for a summary: the room's transcript, as the fake reader holds it, was written as one
        # and rides the successor's prompt.
        assert [text for _agent, text, _id in sent if text.startswith("/handoff-summary")] == []
        summary = (tmp_path / "chats" / room / "summaries" / "1.md").read_text()
        assert summary.startswith("[") and "the owner:" in summary
        (prompt,) = [text for _agent, text, message_id in sent if message_id.startswith("handoff-prompt-")]
        assert "<predecessor-summary>" in prompt and "Carry on" in prompt
        assert "--type codex" in argv_log.read_text() and CREATE_WITHOUT_ACCOUNT_ENV not in argv_log.read_text()
    finally:
        manager.stop()


def test_a_room_is_never_starred_or_fallen_to_as_the_main_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A room is not a main-chat candidate (the multiplayer spec, section 7.3): the star refuses it by hand, and
    does not fall to it when the main chat is deleted, however recently the room was messaged. (The main chat
    keeps the star when a switch makes it a room, which is a different thing: section 7.6.)"""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    stamps = MessageStampStore(path=None)
    stamps.record(ChatId("agent-chat"), at=100.0)
    stamps.record(ChatId("agent-room"), at=200.0)
    manager = AgentManager.build(
        broadcaster,
        mngr_binary=mngr_binary,
        message_stamps=stamps,
        main_chat=MainChatStore(path=tmp_path / MAIN_CHAT_FILENAME),
        chat_files_root=tmp_path / "chats",
    )
    try:
        seed_agent_state(manager, "agent-chat", name="Chat-1")
        seed_agent_state(manager, "agent-room", name="Lounge", harness=HarnessType.ROOM)
        manager.note_agent_list_known()
        assert manager.get_main_chat_id() == ChatId("agent-chat")

        assert manager.make_main_chat(ChatId("agent-room")) is False
        assert manager.get_main_chat_id() == ChatId("agent-chat")

        manager.destroy_chat(ChatId("agent-chat"))

        assert manager.get_main_chat_id() is None
    finally:
        manager.stop()


def test_a_chat_refusing_turns_for_sign_in_notifies_the_app_once_per_run_naming_its_watchers() -> None:
    """The first refused reply posts one notification as the chat's own agent, carrying the pages watching the chat;
    the run's later refusals post nothing, and a refusal after a reply that went through posts again."""
    gateway = RecordingGateway(status=200)
    chat_id = ChatId("agent-5e1f00")
    refused = [{"type": "assistant_message", "content": "Please run /login", "is_auth_error": True}]
    with serve_app(gateway.application) as served:
        manager = AgentManager.build(
            WebSocketBroadcaster(),
            imbue_studio_gateway=GatewayAccess(
                base_url=served.http_url, password=SecretStr("gateway-password-6170"), permissions_override=None
            ),
        )
        seed_agent_state(manager, str(chat_id), name="Trip planning", labels={"user_created": "true"})
        try:
            manager.record_presence(
                chat_id,
                PresenceReport(
                    instance_id="page-7",
                    client_id="client-1",
                    state=PresenceState.VISIBLE,
                    is_focused=True,
                    sequence=1,
                ),
            )
            manager.report_sign_in_failures(chat_id, refused)
            manager.report_sign_in_failures(chat_id, refused)
            manager.report_sign_in_failures(
                chat_id, [{"type": "assistant_message", "content": "Done", "is_auth_error": False}]
            )
            manager.report_sign_in_failures(chat_id, refused)
            # The client posts one call at a time in order, so once a later call settles every report has posted.
            manager._imbue_studio_notifications.mark_chat_read(chat_id).result(timeout=15.0)
        finally:
            manager._imbue_studio_notifications.shutdown()

    notifications = [received for received in gateway.received if received.path.endswith("/notifications")]
    assert [received.path for received in notifications] == [
        "/minds-api-proxy/api/v1/agents/agent-5e1f00/notifications",
        "/minds-api-proxy/api/v1/agents/agent-5e1f00/notifications",
    ]
    assert notifications[0].body == {
        "message": SIGN_IN_NEEDED_MESSAGE,
        "title": "Sign in needed",
        "destination": {"type": "minds:focus-chat", "chatId": "agent-5e1f00"},
        "watched_by": ["page-7"],
    }


_DIGEST_KEY: Final[RecurringChatKey] = RecurringChatKey("routine:morning-digest")
_DIGEST_OPENING_MESSAGE: Final[str] = "Write today's digest"
# When a stand-in agent took its opening message, long before the call commits.
_OPENING_TAKEN_AT: Final[datetime] = datetime(2026, 11, 30, 9, 0, 30, tzinfo=timezone.utc)
# Long against a stand-in agent's taking its opening message, short against the suite.
_SHORT_OPENING_ACCEPTANCE_SECONDS: Final[float] = 1.0
# Long against the microseconds a refusal or a stored answer takes, short against the suite.
_TIME_AN_UNANSWERED_REPEAT_IS_GIVEN_SECONDS: Final[float] = 0.5


def _digest_call(
    request_id: str | None = None,
    account: str | None = None,
    labels: dict[str, str] | None = None,
    title: str = "Morning digest",
    interrupt: bool = False,
    adopt_chat_id: ChatId | None = None,
) -> RecurrenceCall:
    """A routine's call for its recurring chat, under a request id of its own unless one is given."""
    return RecurrenceCall(
        recipe=RecurrenceRecipe(
            title=title,
            template=CreateTemplate.AUTOMATION,
            labels=labels if labels is not None else {"routine": "morning-digest"},
        ),
        opening_message=_DIGEST_OPENING_MESSAGE,
        request_id=request_id if request_id is not None else uuid4().hex,
        interrupt=interrupt,
        account=account,
        adopt_chat_id=adopt_chat_id,
    )


def _recurrence_manager(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr_binary: str,
    store: RecurringChatsStore | None = None,
    **build_arguments: Any,
) -> tuple[AgentManager, RecurringChatsStore]:
    """A manager over the stand-in ``mngr`` given and a pointer file held in memory unless a store is given; with
    it, the store. Every agent the stand-in creates with a first message takes it, as its transcript shows, until
    the test installs a harness of its own; so does every agent sent a message."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    recurring_chats_store = store if store is not None else InMemoryRecurringChatsStore()
    manager = AgentManager.build(
        broadcaster,
        mngr_binary=mngr_binary,
        chat_files_root=tmp_path / "chats",
        recurring_chats_store=recurring_chats_store,
        **build_arguments,
    )
    argv_log = tmp_path / "mngr-argv.log"
    sent_turns: dict[str, list[dict[str, Any]]] = {}

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        sent_turns.setdefault(agent_info.id, []).append(genuine_user_turn(text, f"turn-{message_id}"))
        return SendOutcome.OK

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader(
                [*turns_of_first_messages(argv_log, agent_info.id), *sent_turns.get(agent_info.id, [])]
            ),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    return manager, recurring_chats_store


def _refused(answer: RecurrenceAnswer) -> RecurrenceRefused:
    match answer:
        case RecurrenceRefused():
            return answer
        case _:
            raise AssertionError(f"the call was not refused: {answer}")


def _started(answer: RecurrenceAnswer) -> RecurrenceStarted:
    match answer:
        case RecurrenceStarted():
            return answer
        case _:
            raise AssertionError(f"the call did not start a recurrence: {answer}")


def _wait_until_the_create_has_started(argv_log: Path) -> None:
    wait_until_true(lambda: argv_log.exists() and "create " in argv_log.read_text(), 10, "the create's start")


def test_a_keys_first_call_runs_one_create_from_its_recipe_under_the_chats_id_with_the_opening_message(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recipe's template and labels, and the opening message as the first message."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    try:
        manager.new_recurrence(_DIGEST_KEY, _digest_call())
        (chat,) = manager.get_chat_snapshots()
    finally:
        manager.stop()

    (argv_line,) = argv_log.read_text().splitlines()
    argv = argv_line.split()
    assert argv[:2] == ["create", "Morning-digest"]
    assert argv[argv.index("--id") + 1] == chat.chat_id
    assert f"MINDS_CHAT_ID={chat.chat_id}" in argv
    assert [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"] == ["automation"]
    assert "--label routine=morning-digest" in argv_line
    assert "--label display_name=Morning digest" in argv_line
    assert argv_line.endswith(f"--message {_DIGEST_OPENING_MESSAGE}")


def test_a_keys_first_call_creates_the_chats_agent_carrying_the_id_of_the_chats_first_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The id of a chat's first recurrence is the prefix followed by the chat's id, and the chat's first agent carries
    it as a label and a variable, with the number 1 as a label, from its create on, tracked before the observe stream
    lists it."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    try:
        manager.new_recurrence(_DIGEST_KEY, _digest_call())
        (chat,) = manager.get_chat_snapshots()
        (agent,) = (agent for agent in manager.get_agents() if agent.id == chat.chat_id)
    finally:
        manager.stop()

    recurrence_id = f"recurrence-{chat.chat_id}"
    (argv_line,) = argv_log.read_text().splitlines()
    argv = argv_line.split()
    assert argv[argv.index("--id") + 1] == chat.chat_id
    assert f"--label recurrence_id={recurrence_id}" in argv_line
    assert "--label recurrence_seq=1" in argv_line
    assert f"--env MINDS_RECURRENCE_ID={recurrence_id}" in argv_line
    assert agent.labels[RECURRENCE_ID_LABEL_KEY] == recurrence_id
    assert agent.labels[RECURRENCE_SEQ_LABEL_KEY] == "1"


def test_a_keys_first_call_answers_started_on_recurrence_1_of_the_chat_it_created(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first agent's id is the chat's, and recurrence 1 opens on no event."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, _digest_call())
        (chat,) = manager.get_chat_snapshots()
    finally:
        manager.stop()

    assert answer == RecurrenceStarted(
        chat_id=chat.chat_id,
        answer=StartedRecurrenceAnswer(
            outcome=RecurrenceOutcome.STARTED,
            agent_id=chat.chat_id,
            recurrence=1,
            is_chat_created=True,
            is_busy_replaced=False,
            opening_event_id=None,
            name="Morning-digest",
            display_name="Morning digest",
        ),
    )


def test_after_a_keys_first_call_its_entry_is_at_recurrence_1_with_the_answer_as_its_last_request(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Started, with nothing in flight, and the answer kept for a repeat of the request."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    called_at = datetime.now(timezone.utc)
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        manager.stop()

    entry = store.read().chats[_DIGEST_KEY]
    assert entry.started_at is not None and called_at <= entry.started_at <= datetime.now(timezone.utc)
    assert entry == RecurringChatEntry(
        chat_id=answer.chat_id,
        recurrence=1,
        started_at=entry.started_at,
        last_request=FinishedRecurrenceRequest(request_id=call.request_id, answer=answer.answer),
        in_flight=None,
        abandoned_requests=(),
    )


def _write_mngr_binary_that_copies_a_file_as_its_create_begins(
    tmp_path: Path, source: Path, copy: Path
) -> tuple[str, Path]:
    """A stand-in ``mngr`` whose create first copies ``source`` to ``copy``, when there is one to copy, so that a
    test reads the file as it was when the create began. It then logs its argv, as every command does, and
    succeeds."""
    log_path = tmp_path / "mngr-argv.log"
    script = tmp_path / "fake-mngr"
    script.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "create" ] && [ -e "{source}" ]; then cp "{source}" "{copy}"; fi\n'
        f'printf "%s\\n" "$*" >> "{log_path}"\n'
        "exit 0\n"
    )
    script.chmod(0o755)
    return str(script), log_path


def test_when_the_create_of_a_keys_first_chat_begins_the_file_already_holds_the_call_in_flight_at_recurrence_0(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry is written before the create, under the id minted for the chat, so that a restart can finish or drop
    the call. The stand-in copies the file as its create begins, which an entry written any later is not in."""
    path = tmp_path / RECURRING_CHATS_FILENAME
    copy_made_as_the_create_began = tmp_path / "recurring-chats-as-the-create-began.json"
    mngr_binary, argv_log = _write_mngr_binary_that_copies_a_file_as_its_create_begins(
        tmp_path, path, copy_made_as_the_create_began
    )
    manager, _store = _recurrence_manager(
        broadcaster, tmp_path, monkeypatch, mngr_binary, store=FileRecurringChatsStore(path=path)
    )
    call = _digest_call()
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        manager.stop()

    (create_line,) = argv_log.read_text().splitlines()
    create_argv = create_line.split()
    minted_id = create_argv[create_argv.index("--id") + 1]
    assert answer.chat_id == minted_id
    file_as_the_create_began = FileRecurringChatsStore(path=copy_made_as_the_create_began).read()
    assert file_as_the_create_began.chats == {
        _DIGEST_KEY: RecurringChatEntry(
            chat_id=ChatId(minted_id),
            recurrence=0,
            started_at=None,
            last_request=None,
            in_flight=RecurrenceCallInFlight(
                request_id=call.request_id,
                handoff_id=None,
                next_agent_id=minted_id,
                recipe=call.recipe,
                opening_message=_DIGEST_OPENING_MESSAGE,
                is_busy_replaced=False,
            ),
            abandoned_requests=(),
        )
    }


def test_a_keys_first_call_whose_create_fails_answers_failed_and_leaves_nothing_so_a_repeat_creates_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No chat exists and the key has no entry. The failed chat is gone from every page, with no "Try again", and
    nothing is kept as the key's answer, so the same request id is a new call."""
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    go_path.touch()
    manager, store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr_binary,
        chat_record_store=FileChatRecordStore(root=tmp_path / "chats"),
    )
    pushes = broadcaster.register()
    call = _digest_call()
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, call)
        argv_lines = argv_log.read_text().splitlines()
        chats_after_the_call = store.read().chats
        provisional_chats_after_the_call = manager.get_provisional_chats()
        answer_to_the_repeat = manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        manager.stop()

    failed = RecurrenceFailed(
        answer=FailedRecurrenceAnswer(outcome=RecurrenceOutcome.FAILED, detail="mngr create exited with code 3")
    )
    assert answer == failed
    assert chats_after_the_call == {}
    assert provisional_chats_after_the_call == []
    # The create and its one second try, each followed by the destroy of what it left.
    assert [line.split()[0] for line in argv_lines] == ["create", "destroy", "create", "destroy"]
    create_argv = argv_lines[0].split()
    minted_id = create_argv[create_argv.index("--id") + 1]
    assert argv_lines[3] == f"destroy {minted_id} --force"
    assert not (tmp_path / "chats" / minted_id).exists()

    assert answer_to_the_repeat == failed
    every_argv_line = argv_log.read_text().splitlines()
    assert [line.split()[0] for line in every_argv_line] == ["create", "destroy", "create", "destroy"] * 2
    assert store.read().chats == {}
    completions = [message for message in _drain(pushes) if message["type"] == "provisional_chat_completed"]
    assert [(message["success"], message["error"]) for message in completions] == [(False, None), (False, None)]


def test_a_keys_first_chat_whose_title_another_chat_holds_takes_the_first_free_number(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program's fixed title must not fail the call because a chat already holds it."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    seed_agent_state(manager, f"agent-{uuid4().hex}", name="Morning-digest", labels={"display_name": "Morning digest"})
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert (answer.name, answer.display_name) == ("Morning-digest-2", "Morning digest 2")
    (argv_line,) = argv_log.read_text().splitlines()
    assert argv_line.startswith("create Morning-digest-2 ")
    assert "--label display_name=Morning digest 2 " in argv_line


def test_a_keys_first_call_with_nothing_signed_in_is_refused_no_account_and_touches_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call would create the chat, and no account is signed in."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    for account in read_index().accounts:
        delete_account(account.id)
    try:
        refusal = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.NO_ACCOUNT
    assert refusal.detail == "Connect an AI provider to start chatting."
    assert store.read() == RecurringChatsFile()
    assert not argv_log.exists()


def test_a_keys_first_call_naming_an_account_that_is_not_signed_in_is_refused_and_touches_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another account is signed in, and the call does not fall back to it."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    try:
        refusal = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call(account=f"acct-{uuid4().hex}")))
    finally:
        manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE
    assert "signed out" in refusal.detail
    assert store.read() == RecurringChatsFile()
    assert not argv_log.exists()


@pytest.mark.parametrize(
    ("payload", "words_of_the_detail"),
    [
        pytest.param('{"version": 2, "chats": {}}', "is version 2", id="a newer version"),
        pytest.param("{not json", "not valid JSON", id="cannot be parsed"),
    ],
)
def test_a_pointer_file_this_build_cannot_read_refuses_every_call_as_unavailable_and_is_never_written(
    payload: str,
    words_of_the_detail: str,
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A chat app that cannot read the file must not create a second chat for a key it holds.

    The store here would write over the file, so it is the manager that refuses the call and writes nothing.
    """
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    path = tmp_path / RECURRING_CHATS_FILENAME
    path.write_text(payload)
    manager, _store = _recurrence_manager(
        broadcaster, tmp_path, monkeypatch, mngr_binary, store=UnguardedFileRecurringChatsStore(path=path)
    )
    try:
        refusal = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    assert words_of_the_detail in refusal.detail
    assert path.read_text() == payload
    assert not argv_log.exists()


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param('{"version": 2, "chats": {}}', id="a newer version"),
        pytest.param("{not json", id="cannot be parsed"),
    ],
)
def test_a_pointer_file_this_build_cannot_read_leaves_every_chat_an_ordinary_one_and_is_never_written(
    payload: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no file to read, no chat is recurring: whatever asks which chats a key points at is answered that none
    is, the two routes that name a key are refused, and the file is left as it was."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    path = tmp_path / RECURRING_CHATS_FILENAME
    path.write_text(payload)
    manager, _store = _recurrence_manager(
        broadcaster, tmp_path, monkeypatch, mngr_binary, store=UnguardedFileRecurringChatsStore(path=path)
    )
    try:
        idle_recurring_chat_ids = manager.list_idle_recurring_chat_ids()
        is_answer_dropped = manager.drop_late_answer(ChatId(f"agent-{uuid4().hex}"), _permission_answer("request-1"))
        main_chat_id = manager.get_main_chat_id()
        current = manager.current_recurrence(_DIGEST_KEY)
        removal = manager.remove_recurring_chat_key(_DIGEST_KEY)
    finally:
        manager.stop()

    assert (idle_recurring_chat_ids, is_answer_dropped, main_chat_id) == ([], False, None)
    refusals = [answer for answer in (current, removal) if isinstance(answer, RecurrenceRefused)]
    assert [refusal.reason for refusal in refusals] == [RecurrenceRefusalReason.UNAVAILABLE] * 2
    assert path.read_text() == payload
    assert not argv_log.exists()


def test_a_pointer_file_that_cannot_be_written_refuses_the_call_as_unavailable_and_nothing_runs(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry has to be on disk before the chat is created; without it a restart could not undo the create."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    not_a_directory = tmp_path / "not-a-directory"
    not_a_directory.write_text("")
    manager, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr_binary,
        store=FileRecurringChatsStore(path=not_a_directory / RECURRING_CHATS_FILENAME),
    )
    try:
        refusal = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        refusal_of_another_call = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    assert "could not be written" in refusal.detail
    # The copy in memory is as it was too: the key has no call in flight.
    assert refusal_of_another_call == refusal
    assert manager.get_provisional_chats() == []
    assert not argv_log.exists()


def test_a_secondary_instance_refuses_every_recurrence_call_as_unavailable_and_touches_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview beside the live chat app acts on no chat of the live workspace."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, is_secondary=True)
    try:
        refusal = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    assert "preview" in refusal.detail
    assert store.read() == RecurringChatsFile()
    assert not argv_log.exists()


def test_a_recipe_label_the_chat_app_owns_is_a_request_it_cannot_read_and_writes_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat app sets these labels itself, so a recipe may not restate one."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call(labels={"routine": "morning-digest", "chat_seq": "7", "account": "acct-other"})
    try:
        with pytest.raises(InvalidRecurrenceRequestError, match="account, chat_seq"):
            manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        manager.stop()

    assert store.read() == RecurringChatsFile()
    assert manager.get_provisional_chats() == []
    assert not argv_log.exists()


def test_a_repeat_of_the_call_in_flight_has_no_answer_while_the_call_runs_and_then_gets_the_calls_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller whose connection dropped repeats the call, and must neither start a second recurrence nor be refused
    while the first attempt still runs.

    The create is held open, so nothing can answer the repeat yet. A repeat refused or answered on its own would
    have its answer well within the time it is given here.
    """
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(manager.new_recurrence, _DIGEST_KEY, call)
            _wait_until_the_create_has_started(argv_log)
            repeat = pool.submit(manager.new_recurrence, _DIGEST_KEY, call)
            with pytest.raises(TimeoutError):
                repeat.result(timeout=_TIME_AN_UNANSWERED_REPEAT_IS_GIVEN_SECONDS)
            go_path.touch()
            answer = _started(first.result(timeout=10))
            answer_to_the_repeat = repeat.result(timeout=10)
        finally:
            go_path.touch()
            manager.stop()

    assert answer_to_the_repeat == answer
    (create_line,) = argv_log.read_text().splitlines()
    assert create_line.startswith("create ")


def test_a_repeat_of_the_finished_call_gets_its_stored_answer_and_runs_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key keeps its last request id and the answer it got."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, call))
        file_after_the_call = store.read()
        answer_to_the_repeat = manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        manager.stop()

    assert answer_to_the_repeat == answer
    assert store.read() == file_after_the_call
    (create_line,) = argv_log.read_text().splitlines()
    assert create_line.startswith("create ")


def test_the_started_answer_and_a_repeat_of_it_carry_the_recurrences_id_which_the_pointer_file_does_not_store(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``recurrence_id`` is the prefix followed by the answer's ``agent_id``, so the answer a repeat gets back from the
    pointer file carries it too, though the file stores no field for it."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, call))
        answer_to_the_repeat = _started(manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        manager.stop()

    recurrence_id = f"recurrence-{answer.answer.agent_id}"
    assert answer.recurrence_id == recurrence_id
    assert answer.model_dump(mode="json")["recurrence_id"] == recurrence_id
    assert answer_to_the_repeat.recurrence_id == recurrence_id
    assert RECURRENCE_ID_LABEL_KEY not in store.read().model_dump_json()


def test_a_call_with_another_request_id_while_one_is_in_flight_is_refused_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call at a time for each key."""
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
            _wait_until_the_create_has_started(argv_log)
            file_before_the_other_call = store.read()
            refusal = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
            file_after_the_other_call = store.read()
            go_path.touch()
            _started(in_flight.result(timeout=10))
        finally:
            go_path.touch()
            manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert file_after_the_other_call == file_before_the_other_call
    (create_line,) = argv_log.read_text().splitlines()
    assert create_line.startswith("create ")


def test_an_entry_in_flight_that_no_call_of_this_process_runs_refuses_every_call_as_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call an earlier process of the chat app left in flight: whether its chat was made is not known until it
    is settled, so neither a repeat of it nor another call may create a chat for the key."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    left_in_flight = _digest_call()
    file_left_behind = RecurringChatsFile(
        chats={_DIGEST_KEY: entry_of_first_call_in_flight(left_in_flight, ChatId(f"agent-{uuid4().hex}"))}
    )
    manager, store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr_binary,
        store=InMemoryRecurringChatsStore(recurring_chats=file_left_behind),
    )
    try:
        refusal_of_the_repeat = _refused(manager.new_recurrence(_DIGEST_KEY, left_in_flight))
        refusal_of_another_call = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    assert refusal_of_another_call.reason is RecurrenceRefusalReason.CONVERGING
    assert store.read() == file_left_behind
    assert not argv_log.exists()


def test_a_choice_of_another_account_or_model_is_refused_while_a_keys_first_chat_is_created(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat created on another account moves to it by a handoff as it lands, which would take the opening
    message to an agent the call did not create."""
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    other_account, _ = mint_account_dir()
    commit_account(other_account, "anthropic", "Anthropic")
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
            _wait_until_the_create_has_started(argv_log)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
            provisional_before_the_choice = manager.get_provisional_chat(chat_id)
            with pytest.raises(AgentCreationError, match="recurring"):
                manager.set_launch_choice(chat_id, other_account, ModelPick(model_id="sonnet", effort=None))
            provisional_after_the_choice = manager.get_provisional_chat(chat_id)
            go_path.touch()
            answer = _started(in_flight.result(timeout=10))
        finally:
            go_path.touch()
            manager.stop()

    assert provisional_before_the_choice is not None
    assert provisional_after_the_choice == provisional_before_the_choice
    assert answer.chat_id == chat_id


def test_discarding_a_keys_first_chat_while_it_is_created_fails_the_call_and_destroys_the_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat deleted during a call: the agent its create lands is destroyed, the key has no entry, and nothing is
    kept as its answer."""
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
            _wait_until_the_create_has_started(argv_log)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
            assert manager.discard_provisional_chat(chat_id) is True
            go_path.touch()
            answer = in_flight.result(timeout=10)
        finally:
            go_path.touch()
            manager.stop()

    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED, detail="The chat was deleted while it was being created."
        )
    )
    assert store.read() == RecurringChatsFile()
    assert f"destroy {chat_id} --force" in argv_log.read_text().splitlines()
    assert manager.get_agent_by_id(chat_id) is None
    assert manager.get_provisional_chats() == []


def test_a_keys_first_chat_deleted_while_its_agent_has_not_taken_the_opening_message_fails_as_a_deleted_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat deleted while its call waits for the agent to take the opening message is answered as any chat deleted
    while its recurrence starts, not as an agent that did not accept the message: the key has no entry, and
    nothing is kept as the answer."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr_binary,
        opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS * 5,
    )
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: SendOutcome.OK,
        )
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
            _wait_until_the_create_has_started(argv_log)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
            wait_until_true(lambda: manager.get_agent_by_id(chat_id) is not None, 5, "the create to land")
            manager.destroy_chat(chat_id)
            answer = in_flight.result(timeout=10)
        finally:
            manager.stop()

    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED, detail="The chat was deleted while its recurrence was starting."
        )
    )
    assert store.read() == RecurringChatsFile()


def test_a_keys_first_recurrence_begins_at_the_turn_its_agent_took_the_opening_message_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recurrence 1 begins when the chat's agent takes the opening message, so the time of that turn is the key's
    ``started_at``."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    opening_turn = {
        **genuine_user_turn(_DIGEST_OPENING_MESSAGE, "turn-opening"),
        "timestamp": _OPENING_TAKEN_AT.isoformat(),
    }
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader([opening_turn]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: SendOutcome.OK,
        )
    )
    try:
        _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert store.read().chats[_DIGEST_KEY].started_at == _OPENING_TAKEN_AT


def test_the_record_a_keys_second_call_writes_begins_recurrence_1_at_the_turn_its_agent_took_the_opening_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat of one agent has no record, and its second call writes one. The chat's first agent began recurrence 1
    when it took the opening message, so its entry on the record begins at that turn's time, as the key's
    ``started_at`` did, and not when mngr created the agent."""
    mngr = write_scripted_mngr_binary(tmp_path)
    records = InMemoryChatRecordStore()
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr.binary, chat_record_store=records)
    sent_turns: dict[str, list[dict[str, Any]]] = {}

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        sent_turns.setdefault(agent_info.id, []).append(genuine_user_turn(text, f"turn-{message_id}"))
        return SendOutcome.OK

    def transcript(agent_info: AgentInfo) -> EventsReader:
        first_turns = turns_of_first_messages(mngr.log, agent_info.id)
        return EventsReader(
            [
                *({**turn, "timestamp": _OPENING_TAKEN_AT.isoformat()} for turn in first_turns),
                *sent_turns.get(agent_info.id, []),
            ]
        )

    manager.set_handoff_capabilities(
        HandoffCapabilities(ensure_watcher=transcript, drain_to_composer=lambda agent_info: "", deliver=deliver)
    )
    try:
        first = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = _wait_until_settled(records, first.chat_id)
    finally:
        manager.stop()

    assert (record.agents[0].agent_id, record.agents[0].started_at) == (first.chat_id, _OPENING_TAKEN_AT)


def test_an_opening_message_that_follows_the_create_and_does_not_land_fails_the_call_and_destroys_the_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent that has not taken its opening message holds nothing, so it is destroyed and the key's entry removed. A
    chat that launches fast on codex is switched fast once it is up, so its first message is sent after the create
    rather than by it."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(fast_mode_default=FastModeMode.ON))
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, chat_settings=settings)
    refused_sends: list[tuple[str, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        refused_sends.append((agent_info.id, text))
        return SendOutcome.FAILED

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, _digest_call(account=_openai_account()))
    finally:
        manager.stop()

    create_line, destroy_line = argv_log.read_text().splitlines()
    create_argv = create_line.split()
    assert create_argv[0] == "create" and "--message" not in create_argv
    chat_id = create_argv[create_argv.index("--id") + 1]
    assert refused_sends == [(chat_id, _DIGEST_OPENING_MESSAGE)]
    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED, detail="The chat's agent did not take the opening message."
        )
    )
    assert destroy_line == f"destroy {chat_id} --force"
    assert store.read() == RecurringChatsFile()
    assert manager.get_agent_by_id(chat_id) is None


# The call's thread ends on the error by design, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_keys_first_call_whose_chat_cannot_be_discarded_after_an_error_no_step_names_stays_in_flight(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's agent could not be destroyed, so the key's entry stays in flight, naming the agent that lives on, for
    the key's next call to settle. The callers get the error no step names, not the discard's failure."""
    mngr = write_scripted_mngr_binary(tmp_path)
    mngr.refuse("destroy", "destroy ")
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr.binary)

    def ensure_watcher(agent_info: AgentInfo) -> EventsReader:
        raise OSError("the agent's transcript cannot be opened")

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=ensure_watcher,
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: SendOutcome.OK,
        )
    )
    call = _digest_call()
    try:
        with pytest.raises(OSError, match="the agent's transcript cannot be opened"):
            manager.new_recurrence(_DIGEST_KEY, call)
        (entry,) = store.read().chats.values()
        agent = manager.get_agent_by_id(entry.chat_id)
    finally:
        manager.stop()

    assert entry == entry_of_first_call_in_flight(call, entry.chat_id)
    assert agent is not None
    assert [line.split()[0] for line in mngr.lines()] == ["create", "destroy"]


def test_a_keys_first_call_whose_agent_never_shows_the_opening_as_a_turn_fails_and_leaves_no_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr's create reported the opening message delivered, but the agent's transcript showed no turn carrying it
    within the bound, so the agent did not accept it. The call fails as a failed create does: the agent is destroyed,
    the key has no entry, and no chat is left."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr_binary,
        opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS,
    )
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: SendOutcome.OK,
        )
    )
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, _digest_call())
        chats_after_the_call = manager.get_chat_snapshots()
    finally:
        manager.stop()

    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED,
            detail="The chat's agent did not accept the opening message: no turn carrying it reached its transcript "
            f"within {_SHORT_OPENING_ACCEPTANCE_SECONDS:g}s of its delivery",
        )
    )
    create_line, *after_the_create = argv_log.read_text().splitlines()
    create_argv = create_line.split()
    chat_id = create_argv[create_argv.index("--id") + 1]
    assert create_line.endswith(f"--message {_DIGEST_OPENING_MESSAGE}")
    assert after_the_create == [f"destroy {chat_id} --force"]
    assert store.read() == RecurringChatsFile()
    assert manager.get_agent_by_id(chat_id) is None
    assert chats_after_the_call == []


def test_a_keys_first_call_stamps_the_chat_as_messaged_and_leaves_the_most_recently_used_account_alone(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opening message counts as a message, as any send does; a recurrence does not become the
    account the user's next new chat starts on."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    stamps = MessageStampStore(path=None)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, message_stamps=stamps)
    (account_of_the_users_chats,) = read_index().accounts
    account_of_the_call = _anthropic_account("Automations")
    set_mru(account_of_the_users_chats.id)
    called_at = time.time()
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call(account=account_of_the_call)))
        agent = manager.get_agent_by_id(answer.chat_id)
    finally:
        manager.stop()

    assert agent is not None and agent.labels["account"] == account_of_the_call
    assert called_at <= stamps.read()[answer.chat_id] <= time.time()
    assert read_index().mru == account_of_the_users_chats.id


def test_a_stop_of_the_chat_app_during_a_keys_first_call_undoes_it_and_gives_its_caller_no_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undo the chat app's own stop caused is not a failure of the call: nothing is stored and the caller is
    not answered failed, so that it repeats the request once the chat app is back."""
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
            _wait_until_the_create_has_started(argv_log)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
        finally:
            manager.stop()
            go_path.touch()
        with pytest.raises(RecurrenceInterruptedError):
            in_flight.result(timeout=10)

    assert store.read() == RecurringChatsFile()
    create_line, destroy_line = argv_log.read_text().splitlines()
    assert create_line.startswith("create ")
    assert destroy_line == f"destroy {chat_id} --force"
    assert manager.get_provisional_chats() == []


def test_a_closing_write_that_fails_still_answers_started_and_leaves_the_key_converging_until_a_settle_can_write(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat exists and has taken its opening message, so the recurrence has started whatever the file says.
    The entry stays in flight for the settle. Nothing of the answer is kept in memory: while the file cannot be
    written a repeat of the request is refused as any other call for the key is, and once it can be the settle
    closes the entry and the repeat gets ``started`` on the same chat, with no second create."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    # The opening write is taken, and the closing one refused.
    store = WriteLimitedRecurringChatsStore(writes_left=1)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, store=store)
    manager.note_agent_list_known()
    call = _digest_call()
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, call))
        refusal_of_the_repeat = _refused(manager.new_recurrence(_DIGEST_KEY, call))
        refusal_of_another_call = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        agent = manager.get_agent_by_id(answer.chat_id)
        entries_while_unwritten = store.read().chats
        store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        answer_to_the_repeat_once_written = _started(manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        manager.stop()

    assert answer.answer.recurrence == 1 and agent is not None
    assert entries_while_unwritten == {_DIGEST_KEY: entry_of_first_call_in_flight(call, answer.chat_id)}
    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    assert refusal_of_another_call.reason is RecurrenceRefusalReason.CONVERGING
    assert answer_to_the_repeat_once_written.chat_id == answer.chat_id
    assert answer_to_the_repeat_once_written.answer.recurrence == 1
    (create_line,) = argv_log.read_text().splitlines()
    assert create_line.startswith("create ")


def test_a_keys_first_call_whose_create_cannot_start_answers_failed_and_leaves_no_chat_being_created(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create refused after its chat was listed as being created (its folder cannot be written) runs no
    ``mngr create``, so nothing would ever settle that chat: the call takes it off the list itself, and does not
    leave its id marked as a chat deleted while it was created, which the chat list passes over."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    manager.note_agent_list_known()
    (tmp_path / "chats").write_text("a file where the chats' folders would go")
    pushes = broadcaster.register()
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, _digest_call())
        provisional_chats_after_the_call = manager.get_provisional_chats()
        (destroy_line,) = argv_log.read_text().splitlines()
        minted_id = destroy_line.split()[1]
        # An agent the stream lists under the id is a chat like any other: the list does not pass the id over.
        manager._handle_observe_event(
            make_agent_state_event(_agent_details("Morning-digest", agent_id=MngrAgentId(minted_id)))
        )
        chats_listed_under_the_id = [snapshot.chat_id for snapshot in manager.get_chat_snapshots()]
    finally:
        manager.stop()

    match answer:
        case RecurrenceFailed():
            assert "chats" in answer.answer.detail
        case _:
            raise AssertionError(f"the call did not fail: {answer}")
    assert store.read() == RecurringChatsFile()
    assert provisional_chats_after_the_call == []
    assert destroy_line == f"destroy {minted_id} --force"
    assert chats_listed_under_the_id == [minted_id]
    completions = [message for message in _drain(pushes) if message["type"] == "provisional_chat_completed"]
    assert [(message["success"], message["error"]) for message in completions] == [(False, None)]


def test_an_undo_whose_write_fails_still_answers_failed_and_leaves_the_key_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry of a call that made no chat could not be removed: the caller is still answered, and the entry
    stays in flight for the next start to settle, so no call may create a chat for the key meanwhile."""
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, go_path, _argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    go_path.touch()
    # The opening write is taken, and the one that removes the entry refused.
    store = WriteLimitedRecurringChatsStore(writes_left=1)
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, store=store)
    call = _digest_call()
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, call)
        refusal_of_the_repeat = _refused(manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        manager.stop()

    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(outcome=RecurrenceOutcome.FAILED, detail="mngr create exited with code 3")
    )
    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    (entry,) = store.read().chats.values()
    assert entry.in_flight is not None and entry.in_flight.request_id == call.request_id


# The call's thread ends on the error by design, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_recurrence_call_whose_thread_dies_gives_its_callers_the_error_and_leaves_the_key_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no ``mngr`` to run, not even the undo's destroy can start, and the call's thread ends on that error.
    Its callers must not wait on an answer nobody will give. What the call left is not known, so its entry stays
    in flight for the next start to settle."""
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, str(tmp_path / "no-such-mngr"))
    call = _digest_call()
    try:
        with pytest.raises(ProcessSetupError):
            manager.new_recurrence(_DIGEST_KEY, call)
        refusal_of_the_repeat = _refused(manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        manager.stop()

    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    (entry,) = store.read().chats.values()
    assert entry.in_flight is not None and entry.in_flight.request_id == call.request_id


def test_a_recurrence_call_that_arrives_once_the_chat_app_is_stopping_is_not_taken(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call taken now could only be undone, and its entry would be left in flight for the next start; its caller
    repeats the request once the chat app is back."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    manager.stop()

    with pytest.raises(RecurrenceInterruptedError):
        manager.new_recurrence(_DIGEST_KEY, _digest_call())

    assert store.read() == RecurringChatsFile()
    assert not argv_log.exists()


@pytest.mark.parametrize("title", ["", "   ", "!!!"])
def test_a_recipe_title_no_agent_can_be_named_after_is_a_request_the_chat_app_cannot_read(
    title: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recurring chat is created under its recipe's title, so a title with no usable characters, the empty one
    included, can never work: it is rejected before the key's entry is written, and nothing is kept as an answer."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    try:
        with pytest.raises(InvalidRecurrenceRequestError, match="title"):
            manager.new_recurrence(_DIGEST_KEY, _digest_call(title=title))
    finally:
        manager.stop()

    assert store.read() == RecurringChatsFile()
    assert manager.get_provisional_chats() == []
    assert not argv_log.exists()


def _write_mngr_binary_whose_gated_first_create_fails(tmp_path: Path) -> tuple[str, Path, Path]:
    """A stand-in ``mngr`` whose first create blocks until the returned go-file exists and then exits 3; every later
    create, and every other command, succeeds at once. Every argv is appended to the returned log."""
    go_path = tmp_path / "mngr-go"
    log_path = tmp_path / "mngr-argv.log"
    count_path = tmp_path / "mngr-creates"
    script = tmp_path / "fake-mngr"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log_path}"\n'
        'if [ "$1" = "create" ]; then\n'
        f'    echo x >> "{count_path}"\n'
        f'    if [ "$(wc -l < "{count_path}")" -eq 1 ]; then\n'
        f'        while [ ! -e "{go_path}" ]; do sleep 0.05; done\n'
        "        exit 3\n"
        "    fi\n"
        "fi\n"
        "exit 0\n"
    )
    script.chmod(0o755)
    return str(script), go_path, log_path


def _wait_for_the_create_and_read_the_log(
    manager: AgentManager, chat_id: ChatId, argv_log: Path, is_waiting: threading.Event
) -> tuple[ChatCreationOutcome | None, list[str]]:
    """What a caller that waits on the chat's create is told, and what ``mngr`` had been asked to do by then."""
    is_waiting.set()
    outcome = manager.wait_for_chat_creation(chat_id, timeout=10.0)
    return outcome, argv_log.read_text().splitlines()


def test_a_waited_create_whose_chat_is_discarded_is_told_of_the_delete_once_the_create_has_landed(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary chat discarded while it is created: whoever waits on its create is answered when the create
    lands and its agent has been destroyed, not left to wait out the bound of the wait."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    is_waiting = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            created = manager.create_chat("Short lived")
            waiter = pool.submit(_wait_for_the_create_and_read_the_log, manager, created.chat_id, argv_log, is_waiting)
            _wait_until_the_create_has_started(argv_log)
            assert is_waiting.wait(timeout=10)
            assert manager.discard_provisional_chat(created.chat_id) is True
            go_path.touch()
            outcome, argv_lines_when_told = waiter.result(timeout=20)
        finally:
            go_path.touch()
            manager.stop()

    assert outcome == ChatCreationOutcome(is_created=False, error="The chat was deleted while it was being created.")
    assert argv_lines_when_told[-1] == f"destroy {created.chat_id} --force"


def test_a_waited_create_that_fails_after_its_chat_was_discarded_is_told_of_the_delete(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat is gone from every page, so the reason its create failed for is nobody's to act on: the waiter
    is told the chat was deleted, once the create and its one second try have both ended."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    is_waiting = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            created = manager.create_chat("Short lived")
            waiter = pool.submit(_wait_for_the_create_and_read_the_log, manager, created.chat_id, argv_log, is_waiting)
            _wait_until_the_create_has_started(argv_log)
            assert is_waiting.wait(timeout=10)
            assert manager.discard_provisional_chat(created.chat_id) is True
            go_path.touch()
            outcome, argv_lines_when_told = waiter.result(timeout=20)
        finally:
            go_path.touch()
            manager.stop()

    assert outcome == ChatCreationOutcome(is_created=False, error="The chat was deleted while it was being created.")
    assert [line.split()[0] for line in argv_lines_when_told] == ["create", "destroy", "create"]


def test_a_waited_create_is_told_how_its_second_try_ended_when_the_stream_saw_the_first_tries_agent_come_and_go(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr lists an agent once it is provisioned, so a first try that fails later leaves one the stream has
    listed, and the destroy ahead of the second try has the stream drop it again. That removal forgets the chat's
    per-chat records, and the waiter is still owed the answer of the second try."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, go_path, argv_log = _write_mngr_binary_whose_gated_first_create_fails(tmp_path)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    is_waiting = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            created = manager.create_chat("Second try")
            waiter = pool.submit(_wait_for_the_create_and_read_the_log, manager, created.chat_id, argv_log, is_waiting)
            _wait_until_the_create_has_started(argv_log)
            assert is_waiting.wait(timeout=10)
            half_made = _agent_details("Second-try", agent_id=MngrAgentId(created.chat_id))
            manager._handle_observe_event(make_agent_state_event(half_made))
            manager._handle_observe_event(make_agent_removed_event(half_made.id, half_made.name, half_made.host.id))
            go_path.touch()
            outcome, argv_lines_when_told = waiter.result(timeout=20)
            agent = manager.get_agent_by_id(created.chat_id)
        finally:
            go_path.touch()
            manager.stop()

    assert outcome is not None and outcome.is_created and outcome.error == ""
    assert agent is not None
    assert [line.split()[0] for line in argv_lines_when_told] == ["create", "destroy", "create"]


def _write_mngr_binary_that_cannot_destroy(tmp_path: Path) -> tuple[str, Path]:
    """A stand-in ``mngr`` that logs every argv and succeeds, except that every destroy is refused."""
    log_path = tmp_path / "mngr-argv.log"
    script = tmp_path / "fake-mngr"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log_path}"\n'
        'if [ "$1" = "destroy" ]; then echo "the host did not answer" >&2; exit 1; fi\n'
        "exit 0\n"
    )
    script.chmod(0o755)
    return str(script), log_path


def _codex_manager_whose_opening_message_does_not_land(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mngr_binary: str
) -> tuple[AgentManager, RecurringChatsStore]:
    """A manager whose chats launch fast, so that a codex chat's first message follows its create, and whose every
    send is refused: a key's first call on a codex account creates the agent and then has to undo it."""
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(fast_mode_default=FastModeMode.ON))
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, chat_settings=settings)
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: ListTranscriptReader([]),
            drain_to_composer=lambda agent_info: "",
            deliver=lambda agent_info, text, message_id: SendOutcome.FAILED,
        )
    )
    return manager, store


def test_an_undo_that_cannot_destroy_the_agent_answers_failed_and_leaves_the_call_in_flight(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent lives on, so the key must go on naming it. Removing the entry would leave an agent no key points at,
    and the next call would create a second chat beside it."""
    mngr_binary, argv_log = _write_mngr_binary_that_cannot_destroy(tmp_path)
    manager, store = _codex_manager_whose_opening_message_does_not_land(
        broadcaster, tmp_path, monkeypatch, mngr_binary
    )
    call = _digest_call(account=_openai_account())
    try:
        answer = manager.new_recurrence(_DIGEST_KEY, call)
        (entry,) = store.read().chats.values()
        agent = manager.get_agent_by_id(entry.chat_id)
        refusal_of_the_repeat = _refused(manager.new_recurrence(_DIGEST_KEY, call))
        refusal_of_another_call = _refused(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED, detail="The chat's agent did not take the opening message."
        )
    )
    assert entry == entry_of_first_call_in_flight(call, entry.chat_id)
    assert agent is not None
    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    assert refusal_of_another_call.reason is RecurrenceRefusalReason.CONVERGING
    assert [line.split()[0] for line in argv_log.read_text().splitlines()] == ["create", "destroy"]


def _write_gated_mngr_binary_that_is_gone_once_its_create_lands(tmp_path: Path) -> tuple[str, Path, Path]:
    """A stand-in ``mngr`` whose create blocks until the returned go-file exists, then removes the stand-in itself
    and succeeds: every later ``mngr`` command cannot be started at all. Every argv is appended to the returned
    log."""
    go_path = tmp_path / "mngr-go"
    log_path = tmp_path / "mngr-argv.log"
    script = tmp_path / "fake-mngr"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log_path}"\n'
        f'if [ "$1" = "create" ]; then while [ ! -e "{go_path}" ]; do sleep 0.05; done; rm -- "$0"; fi\n'
        "exit 0\n"
    )
    script.chmod(0o755)
    return str(script), go_path, log_path


# Two threads end on the error by design: the create's, and then the call's.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_discarded_chat_whose_landed_agent_cannot_be_destroyed_still_ends_the_call_waiting_on_its_create(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The create's thread ends on the error of the destroy it could not run. The call waits on that create with
    no bound, so it has to be told the create is over all the same."""
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary_that_is_gone_once_its_create_lands(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, call)
            _wait_until_the_create_has_started(argv_log)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
            assert manager.discard_provisional_chat(chat_id) is True
            go_path.touch()
            with pytest.raises(ProcessSetupError):
                in_flight.result(timeout=20)
        finally:
            go_path.touch()
            manager.stop()

    assert store.read().chats == {_DIGEST_KEY: entry_of_first_call_in_flight(call, chat_id)}


def test_a_recurrence_call_whose_thread_cannot_be_started_is_let_go_and_its_caller_told(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop can end the group the call's thread runs in after the call was taken. Nothing ran for such a call,
    so its entry is removed, and it must not stay the key's running call with an answer nobody will give."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    # The group has ended, as it has late in a stop, while the stop itself is not yet seen by the call.
    manager._creation_cg.__exit__(None, None, None)
    try:
        with pytest.raises(RecurrenceInterruptedError):
            manager.new_recurrence(_DIGEST_KEY, _digest_call())
        # A call with another request id is not refused as converging: the first one was let go.
        with pytest.raises(RecurrenceInterruptedError):
            manager.new_recurrence(_DIGEST_KEY, _digest_call())
    finally:
        manager.stop()

    assert store.read() == RecurringChatsFile()
    assert not argv_log.exists()


@pytest.mark.parametrize("is_rebind", [False, True], ids=["a handoff", "a rebind"])
def test_a_switch_of_a_keys_first_chat_is_refused_as_converging_until_its_call_has_closed(
    is_rebind: bool, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the create has landed the chat is listed as any chat is, while the opening message is still on its way
    to the agent. A switch taken then would retire the agent the message is going to, and an undo of the call
    would destroy an agent under a running handoff."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(fast_mode_default=FastModeMode.ON))
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, chat_settings=settings)
    is_opening_message_on_its_way = threading.Event()
    may_land = threading.Event()
    taken: list[dict[str, Any]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        is_opening_message_on_its_way.set()
        if not may_land.wait(timeout=20):
            return SendOutcome.FAILED
        taken.append(genuine_user_turn(text, f"turn-{message_id}"))
        return SendOutcome.OK

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader(taken),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    (anthropic_account,) = read_index().accounts
    account_of_the_call = _openai_account()
    account_to_switch_to = _openai_account() if is_rebind else anthropic_account.id
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call(account=account_of_the_call))
            assert is_opening_message_on_its_way.wait(timeout=10)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
            begin = manager.begin_rebind if is_rebind else manager.begin_handoff
            with pytest.raises(ChatConvergingError, match="recurrence"):
                begin(chat_id, account_to_switch_to, "", "m-1", HeldSendOrigin.CLIENT)
            may_land.set()
            answer = _started(in_flight.result(timeout=10))
        finally:
            may_land.set()
            manager.stop()

    assert answer.chat_id == chat_id
    assert [line.split()[0] for line in argv_log.read_text().splitlines()] == ["create"]


@pytest.mark.parametrize(
    "is_dropped_by_the_stream_again",
    [
        pytest.param(False, id="the stream still lists the agent"),
        pytest.param(True, id="the stream dropped the agent again"),
    ],
)
def test_a_create_that_fails_after_its_agent_was_provisioned_answers_with_the_creates_own_reason(
    is_dropped_by_the_stream_again: bool,
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mngr lists an agent once it is provisioned, well before its create returns. That listing does not make the
    chat created, and the stream dropping the agent again (the destroy ahead of the second try) does not lose the
    reason the create failed for."""
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    manager.note_agent_list_known()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
            _wait_until_the_create_has_started(argv_log)
            chat_id = store.read().chats[_DIGEST_KEY].chat_id
            half_made = _agent_details("Morning-digest", agent_id=MngrAgentId(chat_id))
            manager._handle_observe_event(make_agent_state_event(half_made))
            if is_dropped_by_the_stream_again:
                manager._handle_observe_event(
                    make_agent_removed_event(half_made.id, half_made.name, half_made.host.id)
                )
            go_path.touch()
            answer = in_flight.result(timeout=20)
        finally:
            go_path.touch()
            manager.stop()

    assert answer == RecurrenceFailed(
        answer=FailedRecurrenceAnswer(outcome=RecurrenceOutcome.FAILED, detail="mngr create exited with code 3")
    )
    assert store.read() == RecurringChatsFile()


def test_a_waited_create_that_fails_is_told_its_reason_though_the_stream_lists_the_agent_it_half_made(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary chat whose create fails after mngr provisioned its agent: the waiter is told the create failed,
    and why, once both tries have ended. The listing of the half-made agent is not a created chat."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path))
    put_stand_in_cli_on_path(tmp_path, "uv", "exit 0", monkeypatch)
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path, create_exit_code=3)
    manager = AgentManager.build(broadcaster, mngr_binary=mngr_binary, chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    is_waiting = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            created = manager.create_chat("Doomed chat")
            waiter = pool.submit(_wait_for_the_create_and_read_the_log, manager, created.chat_id, argv_log, is_waiting)
            _wait_until_the_create_has_started(argv_log)
            assert is_waiting.wait(timeout=10)
            half_made = _agent_details("Doomed-chat", agent_id=MngrAgentId(created.chat_id))
            manager._handle_observe_event(make_agent_state_event(half_made))
            go_path.touch()
            outcome, argv_lines_when_told = waiter.result(timeout=20)
            failed = manager.get_provisional_chat(created.chat_id)
        finally:
            go_path.touch()
            manager.stop()

    assert outcome == ChatCreationOutcome(is_created=False, error="mngr create exited with code 3")
    assert failed is not None and failed.phase is ProvisionalChatPhase.FAILED and failed.error == outcome.error
    assert [line.split()[0] for line in argv_lines_when_told] == ["create", "destroy", "create"]


def test_a_keys_first_call_answers_with_the_name_its_chat_has_when_the_call_closes(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rename is taken while the chat is created, and its agent takes the new name as it lands. The caller
    records the names the answer carries, so the answer, and a repeat's, name the chat as it is."""
    mngr_binary, go_path, argv_log = _write_gated_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, call)
            _wait_until_the_create_has_started(argv_log)
            manager.rename_chat(store.read().chats[_DIGEST_KEY].chat_id, "Evening digest")
            go_path.touch()
            answer = _started(in_flight.result(timeout=10))
            answer_to_the_repeat = manager.new_recurrence(_DIGEST_KEY, call)
        finally:
            go_path.touch()
            manager.stop()

    assert (answer.name, answer.display_name) == ("Evening-digest", "Evening digest")
    assert answer_to_the_repeat == answer


def test_an_opening_message_that_follows_the_create_and_lands_starts_the_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat that launches fast on codex is switched fast once it is up, so its first message is sent after the
    create rather than by it: the call answers started once that send has landed."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    settings = ChatSettingsStore(path=None)
    settings.write(ChatSettings(fast_mode_default=FastModeMode.ON))
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, chat_settings=settings)
    landed_sends: list[tuple[str, str]] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        landed_sends.append((agent_info.id, text))
        return SendOutcome.OK

    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader(
                [genuine_user_turn(text, f"turn-{index}") for index, (_, text) in enumerate(landed_sends)]
            ),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call(account=_openai_account())))
    finally:
        manager.stop()

    (create_line,) = argv_log.read_text().splitlines()
    assert "--message" not in create_line.split()
    assert landed_sends == [(answer.chat_id, _DIGEST_OPENING_MESSAGE)]
    assert answer.answer.recurrence == 1
    assert store.read().chats[_DIGEST_KEY].in_flight is None


_DIGEST_CHAT_NAME: Final[str] = "Morning-digest"
_WRITES_ENOUGH_FOR_ANY_TEST: Final[int] = 1000
# What a key's chat's agents' transcripts hold before the test sends them anything.
_EARLIER_EVENTS: Final[tuple[dict[str, Any], ...]] = ({"event_id": "e-1"}, {"event_id": "e-2"}, {"event_id": "e-3"})
_DIGEST_CHAT_TITLE: Final[str] = "Morning digest"
_DIGEST_FIRST_REQUEST_ID: Final[str] = "first-run"


class _LoggingSender(MutableModel):
    """The send a manager's switches take, logging each send among the stand-in mngr's calls as
    ``deliver <agent id> <message id>``; a send under a refused id does not land. The agent writes a send that lands
    to its transcript as a user turn carrying it, unless the test says what it writes instead."""

    model_config = {"arbitrary_types_allowed": True}

    mngr: ScriptedMngr
    refused_message_ids: set[str] = Field(default_factory=set)
    # A send under one of these ids waits for the gate before it is taken.
    gated_message_ids: set[str] = Field(default_factory=set)
    gate: threading.Event = Field(default_factory=threading.Event)
    # What the agent writes for a send under one of these ids that lands, in place of the user turn: nothing, for an
    # agent that rejects a message mngr reports delivered.
    written_instead: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    # Each agent's transcript as the sends that landed wrote it, by agent id.
    transcripts: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)

    def deliver(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        if message_id in self.gated_message_ids:
            self.gate.wait(timeout=30)
        self.mngr.note(f"deliver {agent_info.id} {message_id}")
        if message_id in self.refused_message_ids:
            return SendOutcome.FAILED
        written = self.written_instead.get(message_id)
        self.transcripts.setdefault(agent_info.id, []).extend(
            written if written is not None else [genuine_user_turn(text, f"turn-{message_id}")]
        )
        return SendOutcome.OK

    def reader(self, agent_info: AgentInfo, earlier_events: Sequence[dict[str, Any]] = ()) -> EventsReader:
        """The agent's transcript: ``earlier_events``, the first message its create carried, then what the sends
        that landed wrote."""
        return EventsReader(
            [
                *earlier_events,
                *turns_of_first_messages(self.mngr.log, agent_info.id),
                *self.transcripts.get(agent_info.id, []),
            ]
        )


class _RecurringChat(FrozenModel):
    """A chat of one agent, and the manager and stores around it."""

    model_config = {"arbitrary_types_allowed": True}

    manager: AgentManager
    pointer_store: WriteLimitedRecurringChatsStore
    record_store: ChatRecordStore
    chat_id: ChatId
    account_id: str
    sender: _LoggingSender


def _signed_in_anthropic_account() -> str:
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")
    return account_id


def _recurring_chat(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    *,
    agent_state: str = "RUNNING",
    activity_state: ActivityState | None = None,
    account_id: str | None = None,
    harness: HarnessType = HarnessType.CLAUDE,
    pointer_writes_left: int | None = None,
    record_store: ChatRecordStore | None = None,
    auto_open: AutoOpenReactor | None = None,
    background_tasks: BackgroundTaskReader | None = None,
    is_keyed: bool = True,
    kept_recurrences: int | None = KEPT_RECURRENCES,
    messenger: RecordingMngrMessenger | None = None,
    opening_acceptance_seconds: float | None = None,
    agent_lister: Callable[[], Sequence[AgentInfo]] | None = None,
) -> _RecurringChat:
    """A key's chat as its first call left it: one claude agent, ``state``, on a signed-in Anthropic account unless
    ``account_id`` names another, and the key's entry at recurrence 1 with nothing in flight. The pointer file takes
    ``pointer_writes_left`` writes when it is given, the records are kept in memory unless a store is given, the
    manager raises windows through ``auto_open`` and reads background tasks through ``background_tasks`` when each
    is given. Unless ``is_keyed``, the pointer file names no chat, and the chat is an ordinary one. Pruning keeps
    ``kept_recurrences`` ended recurrences. The manager messages agents through ``messenger`` when it is given,
    waits ``opening_acceptance_seconds`` for a next agent to take its opening message when it is given, and lists
    mngr's agents afresh through ``agent_lister`` when it is given."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    account = account_id if account_id is not None else _signed_in_anthropic_account()
    recurring_chats = RecurringChatsFile(
        chats={
            _DIGEST_KEY: RecurringChatEntry(
                chat_id=chat_id,
                recurrence=1,
                started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                last_request=FinishedRecurrenceRequest(
                    request_id=_DIGEST_FIRST_REQUEST_ID,
                    answer=StartedRecurrenceAnswer(
                        outcome=RecurrenceOutcome.STARTED,
                        agent_id=chat_id,
                        recurrence=1,
                        is_chat_created=True,
                        is_busy_replaced=False,
                        opening_event_id=None,
                    ),
                ),
                in_flight=None,
                abandoned_requests=(),
            )
        }
    )
    pointer_store = WriteLimitedRecurringChatsStore(
        recurring_chats=recurring_chats if is_keyed else RecurringChatsFile(),
        writes_left=pointer_writes_left if pointer_writes_left is not None else _WRITES_ENOUGH_FOR_ANY_TEST,
    )
    records = record_store if record_store is not None else InMemoryChatRecordStore()
    manager, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=pointer_store,
        chat_record_store=records,
        auto_open=auto_open,
        background_tasks=background_tasks,
        kept_recurrences=kept_recurrences,
        **({} if messenger is None else {"messenger": messenger}),
        **({} if opening_acceptance_seconds is None else {"opening_acceptance_seconds": opening_acceptance_seconds}),
        **({} if agent_lister is None else {"agent_lister": agent_lister}),
    )
    sender = _LoggingSender(mngr=mngr)
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: sender.reader(agent_info, _EARLIER_EVENTS),
            drain_to_composer=lambda agent_info: "",
            deliver=sender.deliver,
        )
    )
    labels = {
        "display_name": _DIGEST_CHAT_TITLE,
        "routine": "morning-digest",
        "project": "inbox",
        RECURRENCE_ID_LABEL_KEY: f"recurrence-{chat_id}",
        RECURRENCE_SEQ_LABEL_KEY: "1",
    }
    if account:
        labels["account"] = account
    seed_agent_state(
        manager,
        chat_id,
        name=_DIGEST_CHAT_NAME,
        state=agent_state,
        labels=labels,
        harness=harness,
        activity_state=activity_state,
    )
    # The recurring chats' routes answer 503 until mngr's agents are read, so a call only ever reaches a manager
    # that has read them; a call left in flight is settled only then.
    manager.note_agent_list_known()
    return _RecurringChat(
        manager=manager,
        pointer_store=pointer_store,
        record_store=records,
        chat_id=chat_id,
        account_id=account,
        sender=sender,
    )


_ROUTINE_ID: Final[str] = "morning-digest"
# The title the routine had when its agent was made, which its call's recipe no longer carries.
_ROUTINE_CHAT_TITLE: Final[str] = "Daily news"


def _chat_to_take_up(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    *,
    name: str = _ROUTINE_ID,
    activity_state: ActivityState | None = None,
    is_account_labelled: bool = False,
    harness: HarnessType = HarnessType.CLAUDE,
    other_key: RecurringChatKey | None = None,
) -> _RecurringChat:
    """An ordinary chat of one agent that no key points at, as the routines library made a routine's before the
    operation: named after the routine unless ``name`` is given, labelled ``routine``, ``display_name`` and
    ``workspace``, with no recurrence and, unless ``is_account_labelled``, no account; an Anthropic account is signed
    in. The pointer file has no entry for the routine's key, and when ``other_key`` is given, that key points at the
    chat."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    account = _signed_in_anthropic_account()
    other_entries = (
        {
            other_key: RecurringChatEntry(
                chat_id=chat_id,
                recurrence=1,
                started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                last_request=None,
                in_flight=None,
                abandoned_requests=(),
            )
        }
        if other_key is not None
        else {}
    )
    pointer_store = WriteLimitedRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats=other_entries), writes_left=_WRITES_ENOUGH_FOR_ANY_TEST
    )
    records = InMemoryChatRecordStore()
    manager, _store = _recurrence_manager(
        broadcaster, tmp_path, monkeypatch, mngr.binary, store=pointer_store, chat_record_store=records
    )
    sender = _LoggingSender(mngr=mngr)
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: sender.reader(agent_info, _EARLIER_EVENTS),
            drain_to_composer=lambda agent_info: "",
            deliver=sender.deliver,
        )
    )
    labels = {"routine": _ROUTINE_ID, "display_name": _ROUTINE_CHAT_TITLE, "workspace": "ws-1"}
    if is_account_labelled:
        labels["account"] = account
    seed_agent_state(manager, chat_id, name=name, labels=labels, harness=harness, activity_state=activity_state)
    return _RecurringChat(
        manager=manager,
        pointer_store=pointer_store,
        record_store=records,
        chat_id=chat_id,
        account_id=account,
        sender=sender,
    )


def test_a_recurrence_of_a_chat_stops_renames_aside_creates_delivers_and_archives_in_that_order(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The previous agent is stopped and renamed aside before the next agent is created under the chat's name, from the
    recipe, as an agent of a new recurrence; the opening message reaches it before the previous agent is archived."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        chat.manager.stop()

    next_id = answer.answer.agent_id
    stop, aside, create, delivery, archive = mngr.lines()
    assert stop == f"stop {_DIGEST_CHAT_NAME}"
    (swap_name,) = aside.removeprefix(f"rename {chat.chat_id} ").split()
    assert swap_name.startswith("recurrence-swap-") and len(swap_name) == len("recurrence-swap-") + 8
    argv = create.split()
    assert argv[:2] == ["create", _DIGEST_CHAT_NAME] and argv[argv.index("--id") + 1] == next_id
    assert [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"] == ["automation"]
    for label in (
        "routine=morning-digest",
        f"chat_id={chat.chat_id}",
        "chat_seq=2",
        f"recurrence_id=recurrence-{next_id}",
        "recurrence_seq=2",
    ):
        assert f"--label {label}" in create
    assert f"--env MINDS_RECURRENCE_ID=recurrence-{next_id}" in create
    assert delivery == f"deliver {next_id} recurrence-{call.request_id}"
    assert archive.startswith(f"rename {chat.chat_id} archived-1-{_DIGEST_CHAT_NAME}-{chat.chat_id} ")
    for label in (f"display_name={_DIGEST_CHAT_TITLE} (archived 1)", f"chat_id={chat.chat_id}", "chat_seq=1"):
        assert f"--label {label}" in archive
    assert "--label archived_at=" in archive


def test_after_a_recurrence_the_record_has_closed_the_previous_agent_and_lists_the_next_as_starting_fresh(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A finished recurrence is one more entry, marked as having started fresh, after an entry closed with the time its
    agent ended; nothing is left in flight."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        chat.manager.stop()

    previous, following = record.agents
    assert (previous.agent_id, previous.seq, previous.final_event_count) == (chat.chat_id, 1, 3)
    assert previous.ended_at is not None
    assert previous.archived_name == f"archived-1-{_DIGEST_CHAT_NAME}-{chat.chat_id}"
    assert (following.agent_id, following.seq, following.is_fresh_start) == (answer.answer.agent_id, 2, True)
    assert (following.account_id, following.lane, following.harness) == (
        chat.account_id,
        "anthropic",
        HarnessType.CLAUDE,
    )
    # The opening message is a turn of the next agent's own, so the entry folds none in.
    assert (following.opening_message_id, following.opening_message) == (None, None)
    assert following.ended_at is None and record.handoff is None and record.rebind is None


# Long against the moment a call takes to commit once it may, short against the suite.
_TIME_A_CALL_IS_GIVEN_TO_COMMIT_TOO_EARLY_SECONDS: Final[float] = 0.5


def test_a_recurrence_commits_once_its_next_agent_takes_the_opening_message_and_not_when_mngr_delivers_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recurrence has started once the next agent has accepted the opening message, which its transcript shows as a
    user turn carrying it. Until that turn appears the call is in flight and the previous agent is not archived; once
    it appears inside the bound, the call commits as any other, and its answer still opens on the switch event, not on
    that turn."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = []
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "deliver ")
        is_answered_before_the_turn = wait(
            [answer], timeout=_TIME_A_CALL_IS_GIVEN_TO_COMMIT_TOO_EARLY_SECONDS
        ).done == {answer}
        entry_before_the_turn = chat.pointer_store.read().chats[_DIGEST_KEY]
        lines_before_the_turn = mngr.lines()
        in_flight = entry_before_the_turn.in_flight
        assert in_flight is not None
        chat.sender.transcripts[in_flight.next_agent_id].append(
            genuine_user_turn(call.opening_message, "turn-taken-late")
        )
        started = _started(answer.result(timeout=10))
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert not is_answered_before_the_turn
    assert entry_before_the_turn.recurrence == 1
    assert not any(line.startswith(f"rename {chat.chat_id} archived-") for line in lines_before_the_turn)
    assert any(line.startswith(f"rename {chat.chat_id} archived-1-") for line in mngr.lines())
    assert (started.answer.recurrence, started.answer.agent_id) == (2, in_flight.next_agent_id)
    assert started.answer.opening_event_id == f"{chat.chat_id}:switch:1"
    assert entry.recurrence == 2 and entry.in_flight is None


def test_a_turn_that_does_not_carry_the_opening_message_is_not_the_next_agent_taking_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a user turn carrying the opening message shows that the next agent accepted it. Neither the model command
    the chat app sends first nor a genuine turn saying something else does, so the call fails and is undone."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS
    )
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = [
        {**genuine_user_turn("/model opus", "turn-model"), "display": "hidden"},
        genuine_user_turn("Write yesterday's digest", "turn-other"),
    ]
    try:
        failed = _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    finally:
        chat.manager.stop()

    assert failed.answer.detail.startswith("The chat's next agent did not accept the opening message: ")
    assert entry.recurrence == 1 and entry.in_flight is None


def test_a_recurrence_answers_started_on_the_next_recurrence_and_moves_the_keys_entry_on(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count goes up by one, the answer opens on the switch event after the previous agent's segment, carries the
    next agent's recurrence id, and is kept for a repeat; the chat was not created."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    called_at = datetime.now(timezone.utc)
    try:
        answer = chat.manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        chat.manager.stop()

    started = _started(answer)
    next_id = started.answer.agent_id
    assert started == RecurrenceStarted(
        chat_id=chat.chat_id,
        answer=StartedRecurrenceAnswer(
            outcome=RecurrenceOutcome.STARTED,
            agent_id=next_id,
            recurrence=2,
            is_chat_created=False,
            is_busy_replaced=False,
            opening_event_id=f"{chat.chat_id}:switch:1",
            name=_DIGEST_CHAT_NAME,
            display_name=_DIGEST_CHAT_TITLE,
        ),
    )
    assert next_id != chat.chat_id and started.recurrence_id == f"recurrence-{next_id}"
    entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    assert entry.started_at is not None and called_at <= entry.started_at
    assert entry == RecurringChatEntry(
        chat_id=chat.chat_id,
        recurrence=2,
        started_at=entry.started_at,
        last_request=FinishedRecurrenceRequest(request_id=call.request_id, answer=started.answer),
        in_flight=None,
        abandoned_requests=(),
    )


@pytest.mark.parametrize(
    ("reported_model_id", "option_id"), [("claude-opus-5-5", "opus[1m]"), ("claude-opus-4-8[1m]", "claude-opus-4-8")]
)
def test_a_recurrence_puts_the_next_agent_on_the_option_the_previous_agents_reported_model_matches(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reported_model_id: str,
    option_id: str,
) -> None:
    """The chat's model carries. Claude's status line records the model as Claude reports it, which is not the catalog
    option's id, so the next agent is put on the option that id matches."""
    mngr = write_scripted_mngr_binary(tmp_path)
    messenger = RecordingMngrMessenger()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, messenger=messenger)
    state_path = get_model_state_path(HarnessType.CLAUDE, chat.manager._get_agent_state_dir(chat.chat_id))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"model": reported_model_id, "effort": "high", "fast": False}))
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    next_id = answer.answer.agent_id
    sends_to_the_next_agent = [message for agent_id, message in messenger.sent if agent_id == next_id]
    assert sends_to_the_next_agent == [f"/model {option_id}", "/effort high", "/fast off"]


def _start_recurrence_in_the_background(
    chat: _RecurringChat, call: RecurrenceCall
) -> tuple[ThreadPoolExecutor, Future[RecurrenceAnswer]]:
    pool = ThreadPoolExecutor(max_workers=1)
    return pool, pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, call)


def _wait_until_logged(mngr: ScriptedMngr, line_start: str) -> None:
    wait_until_true(lambda: any(line.startswith(line_start) for line in mngr.lines()), 10, f"mngr {line_start!r}")


def test_while_a_recurrence_runs_the_record_and_the_pointer_file_name_one_replacement_that_starts_fresh(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record's entry is a replacement that starts fresh, past the point a user can call it off, holding nothing
    and naming the chat's account; the pointer file's call names it by its id."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        record = chat.record_store.read(chat.chat_id)
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        mngr.release("create")
        _started(answer.result(timeout=30))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert record is not None and record.handoff is not None and in_flight is not None
    handoff = record.handoff
    assert (handoff.phase, handoff.is_fresh_start, handoff.trigger_text) == (HandoffPhase.SWITCHING, True, "")
    assert handoff.trigger_message_id == f"recurrence-{call.request_id}"
    assert (handoff.held_sends, handoff.model_pick, handoff.prompt) == ((), None, None)
    assert (handoff.target_account_id, handoff.target_lane, handoff.target_harness) == (
        chat.account_id,
        "anthropic",
        HarnessType.CLAUDE,
    )
    assert (handoff.chat_name, handoff.chat_title, handoff.retiring_seq, handoff.next_seq) == (
        _DIGEST_CHAT_NAME,
        _DIGEST_CHAT_TITLE,
        1,
        2,
    )
    assert in_flight == RecurrenceCallInFlight(
        request_id=call.request_id,
        handoff_id=handoff.handoff_id,
        next_agent_id=handoff.next_agent_id,
        recipe=call.recipe,
        opening_message=call.opening_message,
        is_busy_replaced=False,
    )


def test_a_message_sent_during_a_recurrence_is_held_and_reaches_the_next_agent_after_the_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From the opening writes every send to the chat is held, and is delivered to the next agent once the call is
    answered; until then the record still carries the replacement, so another call is converging."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    chat.sender.gated_message_ids.add("m-held")
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        held_phase = chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        refusal_while_running = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        mngr.release("create")
        started = _started(answer.result(timeout=30))
        refusal_before_delivery = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        chat.sender.gate.set()
        record = _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    next_id = started.answer.agent_id
    assert held_phase is HandoffPhase.SWITCHING
    assert refusal_while_running.reason is RecurrenceRefusalReason.CONVERGING
    assert refusal_before_delivery.reason is RecurrenceRefusalReason.CONVERGING
    deliveries = [line for line in mngr.lines() if line.startswith("deliver ")]
    assert deliveries == [f"deliver {next_id} recurrence-{call.request_id}", f"deliver {next_id} m-held"]
    assert record.handoff is None


def test_the_resume_at_start_leaves_alone_a_replacement_the_pointer_file_names_and_resumes_any_other(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recurrence in flight is never finished as a handoff; a user's switch still is."""
    mngr = write_scripted_mngr_binary(tmp_path)
    recurring_id, ordinary_id = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    account_id = _signed_in_anthropic_account()
    recurring_entry = make_chat_agent_entry(1, recurring_id, is_archived=False, account_id=account_id)
    recurrence_handoff = replacement_handoff_record(
        handoff_id="h-recurrence",
        request_id="run-2",
        started_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
        account=resolve_account(account_id),
        harness=HarnessType.CLAUDE,
        retiring=recurring_entry,
        next_agent_id=f"agent-{uuid4().hex}",
        chat_name=_DIGEST_CHAT_NAME,
        chat_title=_DIGEST_CHAT_TITLE,
        project_label="",
    )
    record_store = InMemoryChatRecordStore()
    record_store.write(ChatRecord(chat_id=ChatId(recurring_id), agents=(recurring_entry,), handoff=recurrence_handoff))
    record_store.write(
        ChatRecord(
            chat_id=ChatId(ordinary_id),
            agents=(make_chat_agent_entry(1, ordinary_id, is_archived=False),),
            handoff=make_chat_handoff_record(
                retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.SWITCHING, handoff_id="h-user"
            ),
        )
    )
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(
            chats={
                _DIGEST_KEY: RecurringChatEntry(
                    chat_id=ChatId(recurring_id),
                    recurrence=1,
                    started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
                    last_request=None,
                    in_flight=RecurrenceCallInFlight(
                        request_id="run-2",
                        handoff_id="h-recurrence",
                        next_agent_id=recurrence_handoff.next_agent_id,
                        recipe=_digest_call().recipe,
                        opening_message=_DIGEST_OPENING_MESSAGE,
                        is_busy_replaced=False,
                    ),
                    abandoned_requests=(),
                )
            }
        )
    )
    manager, _store = _recurrence_manager(
        broadcaster, tmp_path, monkeypatch, mngr.binary, store=pointer_store, chat_record_store=record_store
    )
    manager.set_handoff_capabilities(_handoff_capabilities([]))
    seed_agent_state(manager, recurring_id, name=_DIGEST_CHAT_NAME, labels={"account": account_id})
    seed_agent_state(manager, ordinary_id, name="Chat-1", labels={"display_name": "Chat 1", "account": "acct-1"})
    try:
        manager._resume_handoffs()
        wait_until_true(
            lambda: (record := record_store.read(ChatId(ordinary_id))) is not None
            and (record.handoff is None or record.handoff.phase is HandoffPhase.FAILED),
            15,
            "the user's switch to settle",
        )
    finally:
        manager.stop()

    assert any(line.startswith(f"rename {ordinary_id} archived-1-") for line in mngr.lines())
    assert not any(recurring_id in line for line in mngr.lines())
    recurring_record = record_store.read(ChatId(recurring_id))
    assert recurring_record is not None and recurring_record.handoff == recurrence_handoff


def test_a_recurrence_carries_the_chats_account_project_idle_compaction_and_fast_mode_to_the_next_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings live on the chat, and its next agent is created with them."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.manager.set_fast_mode_state(chat.chat_id, ChatFastModeState(mode=FastModeMode.ON))
    write_autocompact_state(tmp_path / "chats" / chat.chat_id, ChatAutocompactState(is_enabled=False))
    try:
        next_id = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call())).answer.agent_id
        binding = " ".join(
            _account_binding_args(HarnessType.CLAUDE, chat.account_id, chat.manager._get_agent_state_dir(next_id))
        )
    finally:
        chat.manager.stop()

    create = next(line for line in mngr.lines() if line.startswith("create "))
    argv = create.split()
    assert argv[argv.index("--type") + 1] == "claude"
    assert binding in create
    assert "--label project=inbox" in create and "--label autocompact=off" in create
    assert [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"] == ["automation", FAST_ROLE_TEMPLATE]


def test_a_recurrence_on_an_account_the_call_names_moves_the_chat_onto_that_account_and_its_harness(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named account becomes the chat's, on its own harness."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    codex_account = _openai_account()
    try:
        next_id = _started(
            chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(account=codex_account))
        ).answer.agent_id
        record = _wait_until_settled(chat.record_store, chat.chat_id)
        snapshot = chat.manager.get_chat_snapshot(chat.chat_id)
        binding = " ".join(
            _account_binding_args(HarnessType.CODEX, codex_account, chat.manager._get_agent_state_dir(next_id))
        )
    finally:
        chat.manager.stop()

    create = next(line for line in mngr.lines() if line.startswith("create "))
    assert "--type codex" in create and binding in create
    assert (record.agents[1].account_id, record.agents[1].harness) == (codex_account, HarnessType.CODEX)
    assert snapshot is not None and snapshot.active_agent.account_id == codex_account


def test_a_recurrence_of_a_stopped_chat_is_not_busy_and_stops_its_agent_all_the_same(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stopped chat is not busy. Its agent is stopped again all the same, since its tracked state cannot say a
    process is gone."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, agent_state="STOPPED")
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert answer.answer.is_busy_replaced is False
    assert [line.split()[0] for line in mngr.lines()] == ["stop", "rename", "create", "deliver", "rename"]
    assert mngr.lines()[0] == f"stop {_DIGEST_CHAT_NAME}"


def test_a_recurrence_that_may_interrupt_replaces_a_working_chat_and_says_so(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With ``interrupt`` a busy chat is stopped and replaced, and the answer says it was busy."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, activity_state=ActivityState.THINKING)
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(interrupt=True)))
    finally:
        chat.manager.stop()

    assert answer.answer.is_busy_replaced is True
    assert mngr.lines()[0] == f"stop {_DIGEST_CHAT_NAME}"


def _read_lifecycle_of(manager: AgentManager, agent_id: str, state: str) -> None:
    """The observe stream's next reading of an agent's lifecycle, its name and labels kept."""
    with manager._lock:
        agent = manager._agents[agent_id]
        manager._agents[agent_id] = agent.model_copy_update(to_update(agent.field_ref().state, state))
    manager._recompute_activity_state(agent_id, broadcast_on_change=False)


def _recurring_chat_mid_turn(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mngr: ScriptedMngr
) -> _RecurringChat:
    """A key's chat whose agent is mid-turn: a prompt it has not answered and its ``active`` marker down."""
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    state_dir = chat.manager._get_agent_state_dir(chat.chat_id)
    state_dir.mkdir(parents=True)
    chat.manager._ensure_activity_tracking(chat.chat_id)
    chat.manager.update_session_events(
        chat.chat_id, [{"type": "user_message", "timestamp": "2026-11-30T09:00:00Z", "content": "go"}]
    )
    (state_dir / "active").touch()
    _read_lifecycle_of(chat.manager, chat.chat_id, "RUNNING")
    return chat


def test_a_turn_a_recurrence_cut_off_leaves_its_chat_stopped_not_interrupted_when_the_recurrence_is_undone(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call that may interrupt stops the previous agent mid-turn, and that agent's process reads as gone with its
    turn unfinished while the chat switches. The chat app stopped it, so when the create fails and the chat stays on
    that agent, the chat reads stopped, not as a turn that crashed."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat_mid_turn(broadcaster, tmp_path, monkeypatch, mngr)
    status_before = _shown_status(chat.manager, chat.chat_id)
    mngr.hold("create", "create ")
    mngr.refuse("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call(interrupt=True))
    try:
        _wait_until_logged(mngr, "create ")
        _read_lifecycle_of(chat.manager, chat.chat_id, "DONE")
        mngr.release("create")
        _failed(answer.result(timeout=30))
        status_after = _shown_status(chat.manager, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert status_before is ChatStatus.WORKING
    assert status_after is ChatStatus.STOPPED


def test_a_turn_a_recurrence_cut_off_is_not_an_interrupted_turn_once_the_recurrence_has_started(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call that may interrupt stops the previous agent mid-turn and commits, and that agent's process then reads as
    gone with its turn unfinished. The chat app stopped it, so it is not marked interrupted, and the chat reads its
    next agent: nothing offers to resume the stopped agent's turn."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat_mid_turn(broadcaster, tmp_path, monkeypatch, mngr)
    status_before = _shown_status(chat.manager, chat.chat_id)
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(interrupt=True)))
        _wait_until_settled(chat.record_store, chat.chat_id)
        _read_lifecycle_of(chat.manager, chat.chat_id, "DONE")
        with chat.manager._lock:
            is_stopped_agent_interrupted = chat.manager._is_interrupted_locked(chat.chat_id, is_connecting=False)
        snapshot = chat.manager.get_chat_snapshot(chat.chat_id)
    finally:
        chat.manager.stop()

    assert status_before is ChatStatus.WORKING
    assert is_stopped_agent_interrupted is False
    assert snapshot is not None
    assert snapshot.active_agent.agent_id == started.answer.agent_id
    assert snapshot.status is not ChatStatus.INTERRUPTED


def _observe_dead_reading_of_a_new_agent(manager: AgentManager, agent_id: str) -> None:
    """The observer's reading of an agent made just now that it has never read alive: dead, as a probe that lands
    before the harness is up reads it."""
    with manager._lock:
        agent = manager._agents[agent_id]
    manager._handle_observe_event(
        make_agent_state_event(
            _agent_details(
                agent.name,
                agent_id=MngrAgentId(agent_id),
                state=AgentLifecycleState.DONE,
                labels=dict(agent.labels),
                create_time=datetime.now(timezone.utc),
            )
        )
    )
    manager._recompute_activity_state(agent_id, broadcast_on_change=False)


def test_a_recurrences_agent_in_its_first_turn_read_dead_before_it_was_seen_alive_is_listed_working(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A routine's run polls the chat list once its call has answered started, the opening's turn in flight. A dead
    reading of an agent the observer has never read alive is no evidence yet, so the run sees the chat working, not
    interrupted, which would fail it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat_mid_turn(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        _observe_dead_reading_of_a_new_agent(chat.manager, chat.chat_id)
        listed = {snapshot.chat_id: snapshot.status for snapshot in chat.manager.get_chat_snapshots()}
    finally:
        chat.manager.stop()

    assert listed[chat.chat_id] is ChatStatus.WORKING


def test_a_call_finding_its_chats_agent_in_its_first_turn_read_dead_before_it_was_seen_alive_is_refused_busy(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Busy is the chat's status: a dead reading of an agent the observer has never read alive leaves its turn
    working, so a call that may not interrupt is refused, as for any working chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat_mid_turn(broadcaster, tmp_path, monkeypatch, mngr)
    _observe_dead_reading_of_a_new_agent(chat.manager, chat.chat_id)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.BUSY


def test_a_recurrence_waits_for_a_send_on_its_way_to_the_previous_agent_before_it_stops_that_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message belongs to the previous recurrence, and a stop would cut it off."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        with chat.manager.track_connecting_send(chat.chat_id, "m-1", "One more thing") as mark_connecting:
            mark_connecting()
            pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
            with pytest.raises(TimeoutError):
                answer.result(timeout=_TIME_AN_UNANSWERED_REPEAT_IS_GIVEN_SECONDS)
            lines_while_the_send_was_on_its_way = mngr.lines()
        _started(answer.result(timeout=30))
        pool.shutdown()
    finally:
        chat.manager.stop()

    assert lines_while_the_send_was_on_its_way == []
    assert mngr.lines()[0] == f"stop {_DIGEST_CHAT_NAME}"


def test_a_recurrence_stamps_the_chat_as_messaged_and_makes_no_account_the_most_recently_used(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opening message moves the chat up the list, as a routine's run does; the account it ran on is not the one
    the user's next new chat starts on."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    named_account = _signed_in_anthropic_account()
    set_mru(chat.account_id)
    try:
        before = chat.manager.get_chat_snapshot(chat.chat_id)
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(account=named_account)))
        after = chat.manager.get_chat_snapshot(chat.chat_id)
    finally:
        chat.manager.stop()

    assert before is not None and before.last_messaged_at is None
    assert after is not None and after.last_messaged_at is not None
    assert read_index().mru == chat.account_id


def _refuse_and_change_nothing(chat: _RecurringChat, mngr: ScriptedMngr, call: RecurrenceCall) -> RecurrenceRefused:
    """Make ``call``, which must be refused, and check that nothing was touched: the record, the pointer file and
    mngr."""
    record_before = chat.record_store.read(chat.chat_id)
    pointer_file_before = chat.pointer_store.read()
    try:
        refusal = _refused(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        chat.manager.stop()
    assert chat.record_store.read(chat.chat_id) == record_before
    assert chat.pointer_store.read() == pointer_file_before
    assert mngr.lines() == []
    return refusal


@pytest.mark.parametrize(
    ("agent_state", "activity_state", "is_permission_pending", "status"),
    [
        ("RUNNING", ActivityState.THINKING, False, "working"),
        ("RUNNING_BACKGROUND", None, False, "background"),
        ("WAITING", None, True, "attention"),
    ],
    ids=["working", "background", "attention"],
)
def test_a_busy_chat_is_refused_busy_when_the_call_may_not_interrupt_it(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_state: str,
    activity_state: ActivityState | None,
    is_permission_pending: bool,
    status: str,
) -> None:
    """Busy is the chat's status, as its snapshot reports it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, agent_state=agent_state, activity_state=activity_state
    )
    if is_permission_pending:
        with chat.manager._lock:
            chat.manager._pending_permission_ids_by_agent[chat.chat_id] = {"req-1"}
    snapshot = chat.manager.get_chat_snapshot(chat.chat_id)
    assert snapshot is not None and snapshot.status.value == status

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.BUSY


@pytest.mark.parametrize(
    "switch",
    [
        make_chat_handoff_record(retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.SUMMARIZING),
        make_chat_handoff_record(retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.FAILED),
    ],
    ids=["handoff-in-flight", "failed-handoff"],
)
def test_a_chat_in_a_handoff_or_left_in_a_failed_one_is_refused_converging_even_when_the_call_may_interrupt(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch: ChatHandoffRecord
) -> None:
    """A switch the user started, or one that failed and waits for the user, is theirs to end."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.record_store.write(
        ChatRecord(
            chat_id=chat.chat_id,
            agents=(make_chat_agent_entry(1, chat.chat_id, is_archived=False, account_id=chat.account_id),),
            handoff=switch,
        )
    )
    chat.manager.refresh_chat_records()

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(interrupt=True))

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING


def test_a_chat_in_a_rebind_is_refused_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rebind the user started is a switch in flight like a handoff."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.record_store.write(
        ChatRecord(
            chat_id=chat.chat_id,
            agents=(make_chat_agent_entry(1, chat.chat_id, is_archived=False, account_id=chat.account_id),),
            rebind=make_chat_rebind_record(agent_id=chat.chat_id),
        )
    )
    chat.manager.refresh_chat_records()

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING


def test_a_chat_whose_account_was_signed_out_is_refused_signed_out_when_the_call_names_no_other(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's account is the default, and a recurrence does not move a chat off it unasked."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    delete_account(chat.account_id)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.SIGNED_OUT


def test_a_call_naming_an_account_that_is_not_signed_in_is_refused_account_unavailable(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(account="acct-nobody"))

    assert refusal.reason is RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE


def test_a_chat_whose_agent_names_no_account_with_none_signed_in_is_refused_no_account(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent that names no account takes the one a new chat would, and there is none."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, account_id="")
    for account in read_index().accounts:
        delete_account(account.id)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.NO_ACCOUNT


def test_a_chat_the_user_switched_into_a_room_is_refused_room(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A room has no agent to replace."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, account_id="", harness=HarnessType.ROOM)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(interrupt=True))

    assert refusal.reason is RecurrenceRefusalReason.ROOM


def test_a_working_chat_whose_account_was_signed_out_is_refused_busy(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the chat is doing comes before where the next agent would run; once idle it reads signed_out."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, activity_state=ActivityState.THINKING)
    delete_account(chat.account_id)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.BUSY


def _failed(answer: RecurrenceAnswer) -> RecurrenceFailed:
    match answer:
        case RecurrenceFailed():
            return answer
        case _:
            raise AssertionError(f"the call did not fail: {answer}")


_STEPS_BEFORE_THE_CREATE: Final[frozenset[str]] = frozenset({"stop", "rename-aside"})
# How each failure's sentence begins: it names the step that failed.
_FAILURE_DETAIL_OPENINGS: Final[dict[str, str]] = {
    "stop": "The chat's previous agent could not be stopped: ",
    "rename-aside": "The chat's previous agent could not be moved aside for the next one: ",
    "create": "The chat's next agent could not be created: ",
    "create-leaving-an-agent": "The chat's next agent could not be created: ",
    "account-gone": "The account the chat's next agent was to run on is gone: ",
    "model": "The chat's next agent refused the model no-such-model (effort high, fast mode off): ",
    "opening-message": "The chat's next agent did not take the opening message: ",
    "opening-not-accepted": "The chat's next agent did not accept the opening message: ",
}


@pytest.mark.parametrize(
    "failure",
    [
        "stop",
        "rename-aside",
        "create",
        "create-leaving-an-agent",
        "account-gone",
        "model",
        "opening-message",
        "opening-not-accepted",
    ],
)
def test_a_recurrence_whose_step_fails_is_undone_and_the_chat_stays_on_its_previous_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """What the call did is undone in reverse, the next agent destroyed before the previous one takes its name back;
    the previous agent is stopped and not archived, a message held during the call reaches it, and the answer
    ``failed`` is kept for a repeat while a new request runs afresh. An opening message mngr delivered and the next
    agent never took as a turn is a failure like any other."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        record_store=FileChatRecordStore(root=tmp_path / "chats"),
        opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS,
    )
    kept_upload = tmp_path / "chats" / chat.chat_id / "uploads" / "kept.txt"
    kept_upload.parent.mkdir(parents=True)
    kept_upload.write_text("an upload the chat keeps")
    previous_id = chat.chat_id
    call = _digest_call()
    model_state = get_model_state_path(HarnessType.CLAUDE, chat.manager._get_agent_state_dir(previous_id))
    match failure:
        case "stop":
            mngr.refuse("cause", "stop ")
        case "rename-aside":
            mngr.refuse("cause", "recurrence-swap-")
        case "create":
            mngr.refuse("cause", "create ")
        case "create-leaving-an-agent":
            mngr.refuse("cause", "create ")
            mngr.hold("create", "create ")
        case "model":
            model_state.parent.mkdir(parents=True, exist_ok=True)
            model_state.write_text(json.dumps({"model": "no-such-model", "effort": "high", "fast": False}))
        case "opening-message":
            chat.sender.refused_message_ids.add(f"recurrence-{call.request_id}")
        case "opening-not-accepted":
            chat.sender.written_instead[f"recurrence-{call.request_id}"] = []
        case _:
            assert failure == "account-gone"
    mngr.hold("stop", f"stop {_DIGEST_CHAT_NAME}")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "stop ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        next_id = in_flight.next_agent_id
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        if failure == "account-gone":
            delete_account(chat.account_id)
        mngr.release("stop")
        if failure == "create-leaving-an-agent":
            _wait_until_logged(mngr, "create ")
            seed_agent_state(chat.manager, next_id, name=_DIGEST_CHAT_NAME)
            mngr.release("create")
        failed = _failed(answer.result(timeout=30))
        lines_after_the_call = mngr.lines()
        answer_to_the_repeat = chat.manager.new_recurrence(_DIGEST_KEY, call)
        lines_after_the_repeat = mngr.lines()
        previous = chat.manager.get_agent_by_id(previous_id)
        is_next_tracked = chat.manager.get_agent_by_id(next_id) is not None
        record = chat.record_store.read(chat.chat_id)
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        if failure in ("stop", "rename-aside", "create", "create-leaving-an-agent"):
            mngr.stop_refusing("cause")
        elif failure == "model":
            model_state.unlink()
        elif failure == "opening-message":
            chat.sender.refused_message_ids.clear()
        elif failure == "opening-not-accepted":
            chat.sender.written_instead.clear()
        else:
            assert failure == "account-gone"
        afresh = chat.manager.new_recurrence(
            _DIGEST_KEY, _digest_call(account=_signed_in_anthropic_account() if failure == "account-gone" else None)
        )
    finally:
        chat.manager.stop()
        pool.shutdown()

    assert failed.answer.detail.startswith(_FAILURE_DETAIL_OPENINGS[failure])
    rename_back = f"rename {previous_id} {_DIGEST_CHAT_NAME}"
    if failure in _STEPS_BEFORE_THE_CREATE:
        assert not any(line.startswith(f"destroy {next_id}") for line in lines_after_the_call)
    else:
        assert lines_after_the_call.index(f"destroy {next_id} --force") < lines_after_the_call.index(rename_back)
    assert (rename_back in lines_after_the_call) is (failure != "stop")
    assert f"deliver {previous_id} m-held" in lines_after_the_call
    assert not is_next_tracked
    assert previous is not None and previous.name == _DIGEST_CHAT_NAME and "archived_at" not in previous.labels
    assert previous.state == ("RUNNING" if failure == "stop" else "STOPPED")
    assert record is not None and record.handoff is None and record.member_agent_ids == (previous_id,)
    assert kept_upload.exists()
    assert entry.recurrence == 1 and entry.in_flight is None
    assert entry.last_request == FinishedRecurrenceRequest(request_id=call.request_id, answer=failed.answer)
    assert answer_to_the_repeat == failed and lines_after_the_repeat == lines_after_the_call
    _started(afresh)


# Long against a call's steps before and after its wait for the opening message, short against pytest's time limit.
_TIME_A_CALL_TAKES_BESIDE_ITS_WAIT_SECONDS: Final[float] = 4.0


def test_a_call_whose_next_agent_never_takes_the_opening_message_is_answered_failed_once_the_bound_passes(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call waits for the next agent to take the opening message for the bound and no longer, and is answered
    ``failed`` then. A wait that does not end at the bound fails this test once the answer is late, and not at pytest's
    time limit."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS
    )
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = []
    called_at = time.monotonic()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        failed = _failed(
            answer.result(timeout=_SHORT_OPENING_ACCEPTANCE_SECONDS + _TIME_A_CALL_TAKES_BESIDE_ITS_WAIT_SECONDS)
        )
        answered_after = time.monotonic() - called_at
    finally:
        chat.manager.stop()
        pool.shutdown()

    assert failed.answer.detail == (
        "The chat's next agent did not accept the opening message: no turn carrying it reached its transcript "
        f"within {_SHORT_OPENING_ACCEPTANCE_SECONDS:g}s of its delivery"
    )
    assert answered_after >= _SHORT_OPENING_ACCEPTANCE_SECONDS


# The writes of the pointer file a call that replaces its chat's agent makes before its close: the call written down
# as in flight, then the requests the previous agent's stop left pending written into it.
_CALL_WRITES_BEFORE_ITS_CLOSE: Final[int] = 2


def _recurring_chat_with_a_stuck_undo(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    auto_open: AutoOpenReactor | None = None,
) -> tuple[_RecurringChat, RecurrenceCall, RecurrenceFailed]:
    """A key's chat whose call failed at its create and could not rename its previous agent back; with the call and
    its answer. mngr still refuses both."""
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=auto_open)
    mngr.refuse("create", "create ")
    mngr.refuse("back", f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}")
    call = _digest_call()
    return chat, call, _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))


def _fail_next_agents_watch(chat: _RecurringChat, is_failing: threading.Event) -> None:
    """Make the watch of every agent of the chat but its first raise ``OSError`` while ``is_failing`` is set: an
    error no step of a recurrence names, raised once the next agent is created."""

    def ensure_watcher(agent_info: AgentInfo) -> EventsReader:
        if agent_info.id != chat.chat_id and is_failing.is_set():
            raise OSError("the next agent's transcript cannot be opened")
        return chat.sender.reader(agent_info, _EARLIER_EVENTS)

    chat.manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=ensure_watcher, drain_to_composer=lambda agent_info: "", deliver=chat.sender.deliver
        )
    )


# The call's thread ends on the error by design, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_recurrence_whose_step_raises_an_error_no_step_names_is_undone_and_its_callers_get_that_error(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever goes wrong between the call written in flight and the commit is undone in reverse, an error no step
    names included. Its callers get that error, the chat app's own, and it is not kept as the key's last answer, so a
    repeat of the request starts the call again."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    is_failing = threading.Event()
    is_failing.set()
    _fail_next_agents_watch(chat, is_failing)
    call = _digest_call()
    try:
        with pytest.raises(OSError, match="the next agent's transcript cannot be opened"):
            chat.manager.new_recurrence(_DIGEST_KEY, call)
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
        lines_after_the_call = mngr.lines()
        is_failing.clear()
        answer_to_the_repeat = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        chat.manager.stop()

    assert entry.recurrence == 1 and entry.in_flight is None
    assert entry.last_request is not None and entry.last_request.request_id == _DIGEST_FIRST_REQUEST_ID
    assert record is not None and record.handoff is None and record.member_agent_ids == (chat.chat_id,)
    assert previous is not None and previous.name == _DIGEST_CHAT_NAME
    (destroy_next,) = [line for line in lines_after_the_call if line.startswith("destroy ")]
    assert lines_after_the_call.index(destroy_next) < lines_after_the_call.index(
        f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    )
    assert answer_to_the_repeat.answer.recurrence == 2


# The call's thread ends on the error by design, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_recurrence_whose_undo_after_an_error_no_step_names_fails_is_left_stuck_and_its_callers_get_that_error(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    loguru_records: list[str],
) -> None:
    """The undo's own failure is logged and does not hide the error the callers get. The call stays in flight, keeping
    no answer, and the key's next call, here a repeat of it, runs the undo again and is then taken in."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    is_failing = threading.Event()
    is_failing.set()
    _fail_next_agents_watch(chat, is_failing)
    mngr.refuse("destroy", "destroy ")
    call = _digest_call()
    try:
        with pytest.raises(OSError, match="the next agent's transcript cannot be opened"):
            chat.manager.new_recurrence(_DIGEST_KEY, call)
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        mngr.stop_refusing("destroy")
        is_failing.clear()
        answer_to_the_repeat = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        chat.manager.stop()

    assert entry.in_flight is not None and entry.in_flight.request_id == call.request_id
    assert entry.in_flight.failure is None
    assert entry.last_request is not None and entry.last_request.request_id == _DIGEST_FIRST_REQUEST_ID
    assert record is not None and record.handoff is not None
    assert any(record.startswith("ERROR") and "could not be destroyed" in record for record in loguru_records)
    assert answer_to_the_repeat.answer.recurrence == 2


def test_a_recurrence_whose_undo_fails_answers_failed_keeps_no_answer_and_leaves_the_call_in_flight(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat stays converging; nothing is kept as the key's last answer."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, failed = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        snapshot = chat.manager.get_chat_snapshot(chat.chat_id)
    finally:
        chat.manager.stop()

    assert failed.answer.detail.startswith("The chat's next agent could not be created: ")
    assert entry.in_flight is not None and entry.in_flight.request_id == call.request_id
    assert entry.last_request is not None and entry.last_request.request_id == _DIGEST_FIRST_REQUEST_ID
    assert record is not None and record.handoff is not None
    assert snapshot is not None and snapshot.handoff is not None


def test_a_call_that_finds_a_stuck_undo_runs_it_again_keeps_failed_for_the_stuck_request_and_goes_ahead(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the undo succeeds the stuck request's answer is ``failed``, and the arriving call is taken."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, failed = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.stop_refusing("back")
    mngr.stop_refusing("create")
    try:
        answer_to_the_stuck_request = chat.manager.new_recurrence(_DIGEST_KEY, call)
        entry_after_the_retry = chat.pointer_store.read().chats[_DIGEST_KEY]
        arriving = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert answer_to_the_stuck_request == failed
    assert entry_after_the_retry.in_flight is None
    assert entry_after_the_retry.last_request == FinishedRecurrenceRequest(
        request_id=call.request_id, answer=failed.answer
    )
    assert arriving.answer.recurrence == 2


def test_a_call_that_finds_a_stuck_undo_it_cannot_run_either_is_refused_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The undo is tried again by the settle, and left for the next call when it fails again. The settle destroys the
    next agent by its id though mngr lists none, since a create that was refused may have made it all the same."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, _failed_answer = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    assert in_flight is not None
    try:
        lines_before = mngr.lines()
        refusal = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        lines_of_the_retry = mngr.lines()[len(lines_before) :]
        mngr.stop_refusing("back")
        mngr.stop_refusing("create")
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert lines_of_the_retry == [
        f"destroy {in_flight.next_agent_id} --force",
        f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}",
    ]


def test_a_call_arriving_while_a_stuck_undo_is_retried_is_refused_converging_and_the_undo_runs_once(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call at a time for each key: the repeat of the stuck request, whose settle retries its undo, holds the key
    for the whole settle, so a call arriving meanwhile is refused and starts no settle of its own; the stuck request
    keeps its ``failed``. The settle destroys the next agent by its id once, though mngr lists none."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, failed = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    chat.manager.note_agent_list_known()
    in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    assert in_flight is not None
    rename_back = f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    destroy_next = f"destroy {in_flight.next_agent_id} --force"
    mngr.stop_refusing("back")
    mngr.stop_refusing("create")
    mngr.hold("retry", rename_back)
    lines_before = len(mngr.lines())
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        retrying = pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, call)
        try:
            wait_until_true(lambda: rename_back in mngr.lines()[lines_before:], 4, "the retry's rename back")
            arriving = pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, _digest_call())
            wait_until_true(arriving.done, 4, "an answer to the call arriving during the retry")
        finally:
            mngr.release("retry")
        refusal = _refused(arriving.result())
        answer_to_the_retrying_repeat = retrying.result(timeout=30)
        lines_of_both_calls = mngr.lines()[lines_before:]
        answer_to_a_later_repeat = chat.manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert lines_of_both_calls.count(rename_back) == 1
    assert lines_of_both_calls.count(destroy_next) == 1
    assert answer_to_the_retrying_repeat == failed
    assert answer_to_a_later_repeat == failed


def test_a_call_whose_stuck_undo_something_else_closed_is_not_undone_again_and_touches_no_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call at a time for each key: a settle acts only on the call the key's entry names. Once something else has
    closed that call, the key's next call finds none in flight, does nothing to the agents, and goes ahead."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, _failed_answer = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    assert in_flight is not None and in_flight.handoff_id is not None
    rename_back = f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    destroy_next = f"destroy {in_flight.next_agent_id} --force"
    mngr.stop_refusing("back")
    mngr.stop_refusing("create")
    chat.manager._close_undone_replacement(
        _DIGEST_KEY,
        RecurrenceUndo(
            chat_id=chat.chat_id,
            handoff_id=in_flight.handoff_id,
            request_id=call.request_id,
            previous_agent_id=chat.chat_id,
            chat_name=_DIGEST_CHAT_NAME,
            failure=None,
            next_agent_id=None,
            is_renamed_aside=True,
        ),
    )
    lines_before = len(mngr.lines())
    try:
        arriving = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        lines_of_the_call = mngr.lines()[lines_before:]
    finally:
        chat.manager.stop()

    assert arriving.answer.recurrence == 2
    assert rename_back not in lines_of_the_call
    assert destroy_next not in lines_of_the_call


def test_a_recurrence_whose_archival_rename_fails_answers_started_and_the_next_call_archives_that_agent_after_its_commit(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the next agent has taken the opening message the recurrence has started; the archival is finished by the
    key's next call, with its work after its own commit."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    archival_rename = f"rename {chat.chat_id} archived-1-"
    mngr.refuse("archive", archival_rename)
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        previous_after_the_call = chat.manager.get_agent_by_id(chat.chat_id)
        record = _wait_until_settled(chat.record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        mngr.stop_refusing("archive")
        lines_before = mngr.lines()
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        lines_of_the_next_call = mngr.lines()[len(lines_before) :]
        previous_after_the_next_call = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        chat.manager.stop()

    assert answer.answer.recurrence == 2
    assert record.member_agent_ids == (chat.chat_id, answer.answer.agent_id)
    assert previous_after_the_call is not None and "archived_at" not in previous_after_the_call.labels
    commits_own_archival = next(
        index
        for index, line in enumerate(lines_of_the_next_call)
        if line.startswith(f"rename {answer.answer.agent_id} archived-2-")
    )
    owed_archival = next(
        index for index, line in enumerate(lines_of_the_next_call) if line.startswith(archival_rename)
    )
    assert commits_own_archival < owed_archival
    assert previous_after_the_next_call is not None and "archived_at" in previous_after_the_next_call.labels


def test_a_recurrence_whose_closing_write_of_the_pointer_file_fails_answers_started_and_holds_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record lists the next agent, so the recurrence has started. The entry stays in flight, and once the call has
    let go of the key a repeat and another call are both refused while the file cannot be written, since nothing of the
    answer is kept in memory; the settle of the key's next call once it can be writes it first, and that call goes
    ahead."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, pointer_writes_left=_CALL_WRITES_BEFORE_ITS_CLOSE)
    call = _digest_call()
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        _wait_until_no_call_holds_the_key(chat.manager)
        refusal_of_the_repeat = _refused(chat.manager.new_recurrence(_DIGEST_KEY, call))
        refusal_of_another_call = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = _wait_until_settled(chat.record_store, chat.chat_id)
        entry_while_unwritten = chat.pointer_store.read().chats[_DIGEST_KEY]
        chat.pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    assert refusal_of_another_call.reason is RecurrenceRefusalReason.CONVERGING
    assert entry_while_unwritten.recurrence == 1 and entry_while_unwritten.in_flight is not None
    assert entry_while_unwritten.in_flight.request_id == call.request_id
    assert record.member_agent_ids == (chat.chat_id, answer.answer.agent_id)
    assert following.answer.recurrence == 3


def test_a_call_whose_closing_write_fails_holds_its_key_while_it_delivers_the_held_sends(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One owner at a time for each key, until its work after the commit has returned: a call whose entry stays in
    flight still holds its key while it delivers the sends it held, so a call that arrives meanwhile is refused at
    once, starts no settle beside it, and the held send is delivered once."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, pointer_writes_left=_CALL_WRITES_BEFORE_ITS_CLOSE)
    chat.sender.gated_message_ids.add("m-held")
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    arriving_pool = ThreadPoolExecutor(max_workers=1)
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        mngr.release("create")
        started = _started(answer.result(timeout=30))
        chat.pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        arriving = arriving_pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, _digest_call())
        wait_until_true(arriving.done, 4, "an answer to the call arriving while the held send is delivered")
        chat.sender.gate.set()
        _wait_until_settled(chat.record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
    finally:
        chat.sender.gate.set()
        arriving_pool.shutdown()
        pool.shutdown()
        chat.manager.stop()

    assert _refused(arriving.result()).reason is RecurrenceRefusalReason.CONVERGING
    assert mngr.lines().count(f"deliver {started.answer.agent_id} m-held") == 1


class _WindowlessAutoOpenReactor(AutoOpenReactor):
    """A reactor whose request for a chat's window raises an error no step of a recurrence names."""

    def request_open_again(self, chat_id: ChatId) -> None:
        raise RuntimeError(f"the window of chat {chat_id} could not be asked for")


# The call's thread ends on the error by design, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_call_whose_thread_dies_in_its_work_after_the_commit_lets_go_of_its_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The handler of a call's thread that died lets go of that call's own hold on the key, answered or not: a call
    answered ``started`` at its commit whose work after the commit ends on an error no step names gives the key back,
    and the key's next call goes ahead."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor = _WindowlessAutoOpenReactor(ledger=AutoOpenLedger(path=None), shell=FakeShell())
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor)
    try:
        second = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        third = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert (second.answer.recurrence, third.answer.recurrence) == (2, 3)


def test_a_recurrence_whose_chat_is_deleted_meanwhile_destroys_its_next_agent_answers_failed_and_drops_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is kept, so the key's next call creates a chat; an agent made after the delete goes too."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        chat.manager.destroy_chat(chat.chat_id)
        mngr.release("create")
        failed = _failed(answer.result(timeout=30))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert failed.answer.detail == "The chat was deleted while its recurrence was starting."
    assert chat.pointer_store.read().chats == {}
    assert mngr.lines()[-1] == f"destroy {in_flight.next_agent_id} --force"


def test_a_recurrence_the_chat_apps_stop_cuts_short_is_undone_keeps_no_answer_and_gives_its_caller_the_error(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undo the chat app's own stop caused stores no answer, so the caller's repeat starts the recurrence."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        chat.manager._shutdown_event.set()
        mngr.release("create")
        with pytest.raises(RecurrenceInterruptedError):
            answer.result(timeout=30)
        record = chat.record_store.read(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    assert entry.in_flight is None and entry.recurrence == 1
    assert entry.last_request is not None and entry.last_request.request_id == _DIGEST_FIRST_REQUEST_ID
    assert record is not None and record.handoff is None
    lines = mngr.lines()
    assert lines.index(f"destroy {in_flight.next_agent_id} --force") < lines.index(
        f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    )


def test_a_recurrence_whose_undo_cannot_write_the_record_is_left_stuck_and_the_keys_next_call_finishes_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undo that cannot be finished leaves the call in flight, its callers are answered ``failed`` and nothing is
    kept; the key's next call tries the undo again before anything else."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    mngr.refuse("create", "create ")
    mngr.hold("stop", f"stop {_DIGEST_CHAT_NAME}")
    call = _digest_call()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "stop ")
        record_store.is_refusing = True
        mngr.release("stop")
        failed = _failed(answer.result(timeout=30))
        entry_while_stuck = chat.pointer_store.read().chats[_DIGEST_KEY]
        record_while_stuck = record_store.read(chat.chat_id)
        record_store.is_refusing = False
        answer_to_the_repeat = chat.manager.new_recurrence(_DIGEST_KEY, call)
        entry_after_the_retry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record_after_the_retry = record_store.read(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert failed.answer.detail.startswith("The chat's next agent could not be created: ")
    assert entry_while_stuck.in_flight is not None and entry_while_stuck.last_request is not None
    assert entry_while_stuck.last_request.request_id == _DIGEST_FIRST_REQUEST_ID
    assert record_while_stuck is not None and record_while_stuck.handoff is not None
    assert answer_to_the_repeat == failed
    assert entry_after_the_retry.in_flight is None
    assert entry_after_the_retry.last_request == FinishedRecurrenceRequest(
        request_id=call.request_id, answer=failed.answer
    )
    assert record_after_the_retry is not None and record_after_the_retry.handoff is None


def test_a_recurrence_whose_undo_cannot_write_the_pointer_file_keeps_no_answer_so_a_repeat_runs_the_call_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call stays in flight, and its ``failed`` answer could not be written either, so it is not remembered. The
    repeat's settle clears the call, and the repeat runs it again: mngr still refuses the create, so it fails as the
    first did, and this time the answer is kept."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    pointer_store = chat.pointer_store
    mngr.refuse("cause", "create ")
    mngr.hold("create", "create ")
    call = _digest_call()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        pointer_store.writes_left = 0
        mngr.release("create")
        failed = _failed(answer.result(timeout=30))
        entry_while_stuck = pointer_store.read().chats[_DIGEST_KEY]
        pointer_store.writes_left = 100
        answer_to_the_repeat = chat.manager.new_recurrence(_DIGEST_KEY, call)
        entry_after_the_retry = pointer_store.read().chats[_DIGEST_KEY]
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert entry_while_stuck.in_flight is not None and entry_while_stuck.in_flight.request_id == call.request_id
    assert answer_to_the_repeat == failed
    assert entry_after_the_retry.in_flight is None
    assert entry_after_the_retry.last_request == FinishedRecurrenceRequest(
        request_id=call.request_id, answer=failed.answer
    )


def test_a_recurrence_whose_call_cannot_take_what_its_stop_left_pending_fails_before_the_commit_and_is_undone(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the previous agent's stop left pending is written into the call in flight right after the stop, and a write
    that fails there is a failure before the commit. Nothing is created, the chat stays on its previous recurrence, and
    ``failed``, naming that step, is kept for a repeat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("stop", f"stop {_DIGEST_CHAT_NAME}")
    call = _digest_call()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "stop ")
        chat.pointer_store.refused_writes = 1
        mngr.release("stop")
        failed = _failed(answer.result(timeout=30))
        answer_to_the_repeat = chat.manager.new_recurrence(_DIGEST_KEY, call)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert failed.answer.detail.startswith(
        "The requests the chat's previous agent left pending could not be written down: "
    )
    assert not any(line.startswith(("create ", "rename ")) for line in mngr.lines())
    assert previous is not None and (previous.name, previous.state) == (_DIGEST_CHAT_NAME, "STOPPED")
    record = chat.record_store.read(chat.chat_id)
    assert record is not None and record.handoff is None
    entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    assert (entry.recurrence, entry.in_flight) == (1, None)
    assert entry.last_request == FinishedRecurrenceRequest(request_id=call.request_id, answer=failed.answer)
    assert answer_to_the_repeat == failed


def test_a_recurrence_whose_commit_cannot_write_the_record_answers_started_and_the_keys_next_call_finishes_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the next agent has taken the opening message the recurrence has started. What the commit could not write is
    finished by the settle of the key's next call, which is refused while it cannot be, a repeat of the request
    included."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    mngr.hold("archive", f"rename {chat.chat_id} archived-1-")
    call = _digest_call()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, f"rename {chat.chat_id} archived-1-")
        record_store.is_refusing = True
        mngr.release("archive")
        started = _started(answer.result(timeout=30))
        refusal_of_the_repeat = _refused(chat.manager.new_recurrence(_DIGEST_KEY, call))
        refusal_while_unwritten = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record_store.is_refusing = False
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = _wait_until_settled(record_store, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert started.answer.recurrence == 2
    assert refusal_of_the_repeat.reason is RecurrenceRefusalReason.CONVERGING
    assert refusal_while_unwritten.reason is RecurrenceRefusalReason.CONVERGING
    assert following.answer.recurrence == 3
    assert record.member_agent_ids == (chat.chat_id, started.answer.agent_id, following.answer.agent_id)
    assert [entry.is_fresh_start for entry in record.agents] == [False, True, True]


def test_a_recurrence_refused_when_its_record_and_then_its_file_restore_cannot_be_written_is_settled_by_the_next_call(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call that cannot be written down is refused ``unavailable``; when the pointer file cannot be put back either,
    the key's next call clears it, keeps no answer for the refused call, and goes ahead."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore(is_refusing=True)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, pointer_writes_left=1, record_store=record_store)
    refused_call = _digest_call()
    try:
        refusal = _refused(chat.manager.new_recurrence(_DIGEST_KEY, refused_call))
        entry_after_the_refusal = chat.pointer_store.read().chats[_DIGEST_KEY]
        chat.pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        record_store.is_refusing = False
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_settled(record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        answer_to_the_refused_call = _started(chat.manager.new_recurrence(_DIGEST_KEY, refused_call))
    finally:
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    assert entry_after_the_refusal.in_flight is not None
    assert entry_after_the_refusal.in_flight.request_id == refused_call.request_id
    assert following.answer.recurrence == 2
    assert answer_to_the_refused_call.answer.recurrence == 3


def test_a_recurrence_whose_chat_is_deleted_and_whose_next_agent_cannot_be_destroyed_keeps_the_key_until_it_is(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undo that cannot destroy the next agent removes nothing more; the key's next call destroys it, and then finds
    no chat under the key, so it creates one."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        chat.manager.destroy_chat(chat.chat_id)
        mngr.refuse("next", f"destroy {in_flight.next_agent_id}")
        mngr.release("create")
        failed = _failed(answer.result(timeout=30))
        entry_while_stuck = chat.pointer_store.read().chats.get(_DIGEST_KEY)
        mngr.stop_refusing("next")
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert failed.answer.detail == "The chat was deleted while its recurrence was starting."
    assert entry_while_stuck is not None and entry_while_stuck.in_flight == in_flight
    assert mngr.lines().count(f"destroy {in_flight.next_agent_id} --force") == 2
    assert following.answer.is_chat_created and following.chat_id != chat.chat_id


def test_a_key_whose_previous_agents_were_not_archived_takes_its_calls_and_archives_them_once_mngr_can(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An archival a commit could not make is not kept, and holds no call. The key's next call is taken in while the
    archival still fails, and the call that arrives once mngr archives again archives, after its commit, every agent
    the record lists as ended that mngr still lists under another name."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("archive", " archived-")
    try:
        second = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        third = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        mngr.stop_refusing("archive")
        fourth = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        agents = [
            chat.manager.get_agent_by_id(agent_id)
            for agent_id in (chat.chat_id, second.answer.agent_id, third.answer.agent_id)
        ]
    finally:
        chat.manager.stop()

    assert (third.answer.recurrence, fourth.answer.recurrence) == (3, 4)
    assert all(agent is not None and "archived_at" in agent.labels for agent in agents)


def test_an_archival_that_keeps_failing_holds_neither_the_keys_calls_nor_its_removal(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An archival that is owed is not kept and holds nothing. Each commit closes the key's entry though its previous
    agent could not be archived, so while mngr goes on refusing every archival each call of the key is taken in and
    starts its recurrence, and the key can still be removed."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("archive", " archived-")
    try:
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        entry_after_the_commit = chat.pointer_store.read().chats[_DIGEST_KEY]
        third = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        removal = chat.manager.remove_recurring_chat_key(_DIGEST_KEY)
        first_agent = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        chat.manager.stop()

    assert entry_after_the_commit.in_flight is None and entry_after_the_commit.recurrence == 2
    assert third.answer.recurrence == 3
    assert removal is None
    assert first_agent is not None and "archived_at" not in first_agent.labels


def test_a_settle_that_commits_a_call_after_its_chat_was_renamed_leaves_the_archived_previous_agent_as_it_is(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent is archived under the name its entry on the record was closed with. A call whose closing write failed
    stays in flight once its work after the commit has cleared the replacement off the record, and the user renames the
    chat; the key's next call settles the call, and the previous agent, which the commit archived before the rename, is
    not renamed again."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, pointer_writes_left=_CALL_WRITES_BEFORE_ITS_CLOSE)
    try:
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_the_record_carries_no_replacement(chat.record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        chat.pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        chat.manager.rename_chat(chat.chat_id, "Evening digest")
        lines_before = len(mngr.lines())
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
        record = chat.record_store.read(chat.chat_id)
    finally:
        chat.manager.stop()

    assert [line for line in mngr.lines()[lines_before:] if line.startswith(f"rename {chat.chat_id} ")] == []
    assert record is not None and previous is not None and previous.name == record.agents[0].archived_name
    assert following.answer.recurrence == 3


def test_an_ended_agent_under_its_archival_name_without_its_archival_labels_is_still_owed_its_archival() -> None:
    """An agent the record lists as ended is owed its archival until mngr lists it under its archival name and with its
    archival labels; the name alone does not make it archived."""
    chat_id = ChatId("agent-first")
    ended = make_chat_agent_entry(1, chat_id, is_archived=True)
    record = ChatRecord(chat_id=chat_id, agents=(ended, make_chat_agent_entry(2, "agent-second", is_archived=False)))
    assert ended.archived_name is not None
    named_only = AgentStateItem(
        id=chat_id, name=ended.archived_name, state="RUNNING", labels={"display_name": "Digest"}, work_dir=None
    )

    assert _ended_agents_left_unarchived(record, {chat_id: named_only}) == ((ended, ended.archived_name, "Digest"),)


def test_an_ended_agent_under_its_archival_name_without_its_archival_labels_gets_them_by_mngr_label(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent mngr lists under its archival name without its archival labels is given them by ``mngr label``, since
    mngr renames nothing, and so sets no label, when an agent already has the name it is given; the agent then stops
    being owed its archival."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("archive", f"rename {chat.chat_id} archived-1-")
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
        current = chat.manager.get_agent_by_id(started.answer.agent_id)
    finally:
        chat.manager.stop()
    record = chat.record_store.read(chat.chat_id)
    assert previous is not None and current is not None and record is not None
    archival_name = record.agents[0].archived_name
    assert archival_name is not None and "archived_at" not in previous.labels
    mngr.stop_refusing("archive")
    listing = [
        _listed_agent(tmp_path, chat.chat_id, archival_name, dict(previous.labels)),
        _listed_agent(tmp_path, current.id, current.name, dict(current.labels)),
    ]
    restarted, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=chat.pointer_store,
        chat_record_store=chat.record_store,
        agent_lister=lambda: listing,
    )
    lines_before = len(mngr.lines())
    try:
        restarted.start_without_observe()
        wait_until_true(
            lambda: (agent := restarted.get_agent_by_id(chat.chat_id)) is not None and "archived_at" in agent.labels,
            8,
            "the archival labels on the agent already under its archival name",
        )
        _wait_until_no_call_holds_the_key(restarted)
        labelled = restarted.get_agent_by_id(chat.chat_id)
    finally:
        restarted.stop()

    lines = mngr.lines()[lines_before:]
    assert [line for line in lines if line.startswith(f"rename {chat.chat_id} ")] == []
    assert [line.split(" --label ")[0] for line in lines if line.startswith(f"label {chat.chat_id} ")] == [
        f"label {chat.chat_id}"
    ]
    assert labelled is not None and labelled.name == archival_name


def test_a_repeat_answered_from_the_pointer_file_is_answered_while_an_archival_its_key_owes_is_slow(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the call that holds the key archives the agents its chat ended that a commit could not archive. A repeat of
    the key's last request, answered from the pointer file, holds nothing: while mngr is slow to archive, it is
    answered at once and renames nothing."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("archive", " archived-")
    call = _digest_call()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        _wait_until_no_call_holds_the_key(chat.manager)
        mngr.stop_refusing("archive")
        mngr.hold("archive", " archived-")
        lines_before = len(mngr.lines())
        repeat = pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, call)
        wait_until_true(repeat.done, 4, "an answer to the repeat while an archival is slow")
        lines_of_the_repeat = mngr.lines()[lines_before:]
    finally:
        mngr.release("archive")
        pool.shutdown()
        chat.manager.stop()

    assert _started(repeat.result()).answer == started.answer
    assert lines_of_the_repeat == []


def test_a_call_whose_key_owes_an_archival_is_answered_while_it_is_slow_and_archives_with_its_work_after_the_commit(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call that holds the key archives the agents its chat ended that an earlier commit could not archive, with
    its work after the commit, so an archival that is slow delays no answer: the call is answered at its commit while
    that archival is still under way, and archives the agent before it lets go of the key."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    archival_rename = f"rename {chat.chat_id} archived-1-"
    mngr.refuse("archive", archival_rename)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        mngr.stop_refusing("archive")
        mngr.hold("archive", archival_rename)
        try:
            following = pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, _digest_call())
            wait_until_true(following.done, 8, "an answer to the call while its key's owed archival is slow")
        finally:
            mngr.release("archive")
        _wait_until_no_call_holds_the_key(chat.manager)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert _started(following.result()).answer.recurrence == 3
    assert previous is not None and "archived_at" in previous.labels


def test_a_recurrence_whose_rename_aside_fails_still_renames_the_previous_agent_back(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rename mngr reports as failed may have happened all the same (one that ran out of time), so the undo renames
    the previous agent back to the chat's name whatever the chat app thinks it is called."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("aside", "recurrence-swap-")
    try:
        _failed(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    renames = [line for line in mngr.lines() if line.startswith("rename ")]
    assert renames[-1] == f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    assert renames[0].startswith(f"rename {chat.chat_id} recurrence-swap-")


def _admit_against(
    chat: _RecurringChat, call: RecurrenceCall, resolved_for: AgentStateItem, account: Account
) -> RecurrenceAnswer:
    """Admit ``call`` as if its account had been resolved, outside the lock, as ``account`` for ``resolved_for``; the
    window between the two holds is where a lane can go or a rebind can land."""
    with chat.manager._lock:
        admission = chat.manager._admit_recurrence_call_locked(_DIGEST_KEY, call, None, resolved_for, account, None)
    if not admission.answer.done():
        raise AssertionError("the call was admitted")
    return admission.answer.result()


def test_a_call_whose_account_runs_on_a_lane_this_build_lacks_is_refused_account_unavailable(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next agent would run on an account the chat app cannot run, which waiting does not cure."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    agent = chat.manager.get_agent_by_id(chat.chat_id)
    assert agent is not None
    stray = Account(id="acct-stray", lane="no-such-lane", seq=9, display="Stray")
    try:
        refusal = _refused(_admit_against(chat, _digest_call(), agent, stray))
    finally:
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE
    assert chat.pointer_store.read().chats[_DIGEST_KEY].in_flight is None and mngr.lines() == []


def test_a_call_whose_chat_was_rebound_while_its_account_was_resolved_is_refused_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next agent runs on the chat's account, and a rebind that lands meanwhile changed it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    resolved_for = chat.manager.get_agent_by_id(chat.chat_id)
    assert resolved_for is not None
    rebound_to = _signed_in_anthropic_account()
    seed_agent_state(
        chat.manager, chat.chat_id, name=_DIGEST_CHAT_NAME, labels={**resolved_for.labels, "account": rebound_to}
    )
    try:
        refusal = _refused(_admit_against(chat, _digest_call(), resolved_for, resolve_account(chat.account_id)))
    finally:
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert chat.pointer_store.read().chats[_DIGEST_KEY].in_flight is None and mngr.lines() == []


def test_a_recurrence_whose_undo_cannot_destroy_the_next_agent_removes_nothing_more_and_stays_in_flight(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The previous agent keeps its temporary name while the next one holds the chat's, and the record and the key's
    entry still name the call, for the key's next call to finish."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("destroy", "destroy ")
    call = _digest_call()
    chat.sender.refused_message_ids.add(f"recurrence-{call.request_id}")
    try:
        failed = _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
        refusal_while_stuck = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert failed.answer.detail.startswith("The chat's next agent did not take the opening message: ")
    assert not any(line == f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}" for line in mngr.lines())
    assert previous is not None and previous.name.startswith("recurrence-swap-")
    assert entry.in_flight is not None and entry.in_flight.request_id == call.request_id
    assert record is not None and record.handoff is not None
    assert refusal_while_stuck.reason is RecurrenceRefusalReason.CONVERGING


def test_a_recurrence_whose_pointer_file_cannot_be_written_is_refused_unavailable_with_nothing_touched(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pointer file that cannot be written refuses the call before anything is touched."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, pointer_writes_left=0)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE


def test_a_recurrence_whose_record_cannot_be_written_is_refused_unavailable_and_its_pointer_file_put_back(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call is written down in the pointer file and then in the record; when the record cannot be written, the
    pointer file is put back as it was and the call is refused."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, record_store=RefusingChatRecordStore(is_refusing=True)
    )

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call())

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    assert chat.pointer_store.writes_left == _WRITES_ENOUGH_FOR_ANY_TEST - 2


def test_a_recurrence_that_may_interrupt_replaces_a_chat_waiting_on_a_permission_request_and_says_so(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recurrence blocked on a permission request is busy, and ``interrupt`` replaces it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, agent_state="WAITING")
    with chat.manager._lock:
        chat.manager._pending_permission_ids_by_agent[chat.chat_id] = {"req-1"}
    try:
        status = chat.manager.get_chat_snapshot(chat.chat_id)
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(interrupt=True)))
    finally:
        chat.manager.stop()

    assert status is not None and status.status.value == "attention"
    assert answer.answer.is_busy_replaced is True
    assert mngr.lines()[0] == f"stop {_DIGEST_CHAT_NAME}"


def _reactor_over_one_client() -> tuple[AutoOpenReactor, FakeShell]:
    """A window reactor, not started, over a shell with one client connected: a test flushes it itself."""
    shell = FakeShell(clients=[connected_client("c1")])
    return AutoOpenReactor(ledger=AutoOpenLedger(path=None), shell=shell), shell


def _windows_shown(shell: FakeShell) -> list[tuple[str, str | None]]:
    """Each show the shell was asked for, as the path it shows and the client it shows it to."""
    return [(show.path, show.client) for show in shell.shows]


def test_a_keys_first_call_raises_its_chats_window_once(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recurrence 1, which the call that creates the chat starts, raises the window too."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    reactor, shell = _reactor_over_one_client()
    manager, _store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary, auto_open=reactor)
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        reactor.flush()
        reactor.flush()
    finally:
        manager.stop()

    assert _windows_shown(shell) == [(chat_root_path(answer.chat_id), "c1")]


def _flush_once_owed(reactor: AutoOpenReactor, chat_id: ChatId) -> None:
    """Flush the reactor once the chat is owed a window: a later call asks for it after its answer."""
    wait_until_true(lambda: chat_id in reactor.pending_chat_ids(), 5, f"chat {chat_id} to be owed its window")
    reactor.flush()


def test_each_later_call_of_a_key_raises_its_chats_window_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window is raised once for each recurrence, though the chat was shown before."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, shell = _reactor_over_one_client()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor)
    reactor.request_open(chat.chat_id)
    reactor.flush()
    try:
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _flush_once_owed(reactor, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _flush_once_owed(reactor, chat.chat_id)
    finally:
        chat.manager.stop()

    assert _windows_shown(shell) == [(chat_root_path(chat.chat_id), "c1")] * 3


@pytest.mark.parametrize("ending", ["refused", "failed", "stuck-undo-retried", "handoff"])
def test_a_call_that_starts_no_recurrence_and_a_users_handoff_raise_no_window(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    """The window is raised after a commit, and only then; a switch inside a recurrence is no commit of one."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, shell = _reactor_over_one_client()
    match ending:
        case "refused":
            chat = _recurring_chat(
                broadcaster, tmp_path, monkeypatch, mngr, activity_state=ActivityState.THINKING, auto_open=reactor
            )
            _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        case "failed":
            chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor)
            mngr.refuse("create", "create ")
            _failed(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        case "stuck-undo-retried":
            chat, call, _failed_answer = _recurring_chat_with_a_stuck_undo(
                broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor
            )
            mngr.stop_refusing("back")
            _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        case _:
            assert ending == "handoff"
            chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor)
            chat.manager.begin_handoff(chat.chat_id, _openai_account(), "Carry on", "m-1", HeldSendOrigin.CLIENT)
            assert len(_wait_until_settled(chat.record_store, chat.chat_id).agents) == 2
    try:
        reactor.flush()
    finally:
        chat.manager.stop()

    assert reactor.pending_chat_ids() == set()
    assert shell.shows == []


@pytest.mark.parametrize("call_of_the_key", ["first", "later"])
def test_a_call_whose_closing_write_of_the_pointer_file_fails_still_raises_the_chats_window(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call_of_the_key: str
) -> None:
    """The recurrence has started once its agent has taken the opening message, whatever the pointer file says, so its
    window is raised."""
    reactor, shell = _reactor_over_one_client()
    if call_of_the_key == "first":
        mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
        # The opening write is taken, and the closing one refused.
        store = WriteLimitedRecurringChatsStore(writes_left=1)
        manager, _store = _recurrence_manager(
            broadcaster, tmp_path, monkeypatch, mngr_binary, store=store, auto_open=reactor
        )
    else:
        chat = _recurring_chat(
            broadcaster,
            tmp_path,
            monkeypatch,
            write_scripted_mngr_binary(tmp_path),
            pointer_writes_left=_CALL_WRITES_BEFORE_ITS_CLOSE,
            auto_open=reactor,
        )
        manager, store = chat.manager, chat.pointer_store
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _flush_once_owed(reactor, answer.chat_id)
    finally:
        manager.stop()

    in_flight = store.read().chats[_DIGEST_KEY].in_flight
    assert in_flight is not None and in_flight.next_agent_id == answer.answer.agent_id
    assert _windows_shown(shell) == [(chat_root_path(answer.chat_id), "c1")]


def test_a_recurrence_is_owed_its_window_only_once_it_has_started(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window never opens on a run that has not begun, so it is asked for after the commit."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, shell = _reactor_over_one_client()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        owed_while_the_create_is_held = reactor.pending_chat_ids()
        mngr.release("create")
        _started(answer.result(timeout=30))
        _flush_once_owed(reactor, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert owed_while_the_create_is_held == set()
    assert _windows_shown(shell) == [(chat_root_path(chat.chat_id), "c1")]


def test_a_commit_the_keys_next_call_finishes_asks_for_the_chats_window_as_it_finishes(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asking for the window is a step of the commit, wherever the commit runs; here the key's next call finishes it
    before its own create."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, _shell = _reactor_over_one_client()
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store, auto_open=reactor)
    mngr.hold("archive", f"rename {chat.chat_id} archived-1-")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    next_pool, following = None, None
    try:
        _wait_until_logged(mngr, f"rename {chat.chat_id} archived-1-")
        record_store.is_refusing = True
        mngr.release("archive")
        _started(answer.result(timeout=30))
        owed_while_unfinished = reactor.pending_chat_ids()
        record_store.is_refusing = False
        mngr.hold("next-create", "create ")
        next_pool, following = _start_recurrence_in_the_background(chat, _digest_call())
        wait_until_true(
            lambda: sum(line.startswith("create ") for line in mngr.lines()) == 2, 5, "the next call's create"
        )
        owed_while_the_next_call_creates = reactor.pending_chat_ids()
        mngr.release("next-create")
        _started(following.result(timeout=30))
    finally:
        pool.shutdown()
        if next_pool is not None:
            next_pool.shutdown()
        chat.manager.stop()

    assert owed_while_unfinished == set()
    assert owed_while_the_next_call_creates == {chat.chat_id}


def _has_settled_on_agents(store: ChatRecordStore, chat_id: ChatId, count: int) -> bool:
    record = store.read(chat_id)
    return record is not None and record.handoff is None and len(record.agents) == count


def test_a_recurrences_switch_is_broadcast_with_the_divider_a_read_draws_and_a_handoff_inside_it_without_one(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The event is fed both ways, live as the next agent is adopted and on a read of the chat, and the two agree; a
    user's handoff inside the recurrence begins none."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    state = build_test_state(agent_manager=chat.manager)
    stream = state.event_queues.register(str(chat.chat_id))
    try:
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_settled(chat.record_store, chat.chat_id)
        read = create_application(state).test_client().get(f"/api/chats/{chat.chat_id}/events").get_json()
        chat.manager.begin_handoff(chat.chat_id, _openai_account(), "Carry on", "m-1", HeldSendOrigin.CLIENT)
        wait_until_true(lambda: _has_settled_on_agents(chat.record_store, chat.chat_id, 3), 5, "the handoff")
        broadcast = _streamed_so_far(stream)
    finally:
        state.shutdown()
        chat.manager.stop()

    into_the_recurrence, inside_it = (event for event in broadcast if event["type"] == AGENT_SWITCH_EVENT_TYPE)
    assert into_the_recurrence["recurrence_start"]["recurrence"] == 2
    assert [event for event in read["events"] if event["type"] == AGENT_SWITCH_EVENT_TYPE] == [into_the_recurrence]
    assert "recurrence_start" not in inside_it


# Long enough for a watcher to stream what its agent wrote, well past its emit cycle's least interval.
_STREAMED_WITHIN_SECONDS: Final[float] = 2.0


def _empty_claude_transcript_of(tmp_path: Path, agent_id: str) -> tuple[AgentInfo, Path]:
    """Give an agent the manager finds under the host dir ``tmp_path`` an empty claude transcript; returns the agent
    as a watcher reads it, and its session file. Every fixture transcript has the same session id, so each agent's
    has a config dir of its own, which the env file in its state dir names."""
    fixture_info, session_file = make_agent_fixture(tmp_path / "transcripts" / agent_id, agent_id, session_events=())
    shutil.copytree(fixture_info.agent_state_dir, agent_state_dir(tmp_path, agent_id), dirs_exist_ok=True)
    return fixture_info, session_file


class _StreamedChat(FrozenModel):
    """A chat whose agents keep claude transcripts that the app state's own watchers read, and that a page streams."""

    model_config = {"arbitrary_types_allowed": True}

    chat: _RecurringChat
    state: ChatAppState
    # The manager's host dir, under which each agent's state dir is.
    host_dir: Path
    stream: "queue.Queue[dict[str, Any] | None]"
    # Each agent's transcript as a watcher reads it, and its session file, by agent id.
    transcripts: dict[str, tuple[AgentInfo, Path]]

    def watch(self, agent_id: str) -> TranscriptReader:
        """The agent's watcher, as a page or a switch builds it, its transcript made empty on first need."""
        if agent_id not in self.transcripts:
            self.transcripts[agent_id] = _empty_claude_transcript_of(self.host_dir, agent_id)
        return self.state.get_or_create_watcher(self.transcripts[agent_id][0])

    def write(self, agent_id: str, uuid: str, text: str) -> None:
        """The agent writes a user turn carrying ``text`` to its transcript."""
        _append_claude_user_message(self.transcripts[agent_id][1], uuid, text)

    def read(self) -> list[dict[str, Any]]:
        """The chat's events as a page that loads it reads them."""
        return (
            create_application(self.state)
            .test_client()
            .get(f"/api/chats/{self.chat.chat_id}/events")
            .get_json()["events"]
        )


def _streamed_chat(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    *,
    is_keyed: bool = True,
    taken_prefix: str = "",
    opening_acceptance_seconds: float | None = None,
) -> _StreamedChat:
    """A ``_recurring_chat`` (an ordinary one unless ``is_keyed``) whose agents' transcripts, empty at first, the app
    state's watchers read, and whose stream a page has open. A send that lands is written to
    its agent's transcript as a user turn, prefixed with ``taken_prefix``: an agent that records a message other than
    the one sent never takes its opening message."""
    chat = _recurring_chat(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        is_keyed=is_keyed,
        opening_acceptance_seconds=opening_acceptance_seconds,
    )
    state = build_test_state(agent_manager=chat.manager)
    streamed = _StreamedChat(
        chat=chat,
        state=state,
        host_dir=tmp_path,
        stream=state.event_queues.register(str(chat.chat_id)),
        transcripts={chat.chat_id: _empty_claude_transcript_of(tmp_path, chat.chat_id)},
    )

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        streamed.write(agent_info.id, f"turn-{message_id}", f"{taken_prefix}{text}")
        return SendOutcome.OK

    chat.manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: streamed.watch(agent_info.id),
            drain_to_composer=lambda agent_info: "",
            deliver=deliver,
        )
    )
    streamed.watch(chat.chat_id)
    return streamed


# Long enough for a watcher to stream what its agent wrote, well past its emit cycle's least interval.
_STREAMED_WITHIN_SECONDS: Final[float] = 2.0


def _streamed_until(
    stream: "queue.Queue[dict[str, Any] | None]", is_awaited: Callable[[dict[str, Any]], bool]
) -> list[dict[str, Any]]:
    """What the stream carries until an event ``is_awaited`` arrives, that one included, or the time runs out."""
    received: list[dict[str, Any]] = []
    deadline = time.monotonic() + _STREAMED_WITHIN_SECONDS
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            event = stream.get(timeout=remaining)
        except queue.Empty:
            break
        if event is None:
            break
        received.append(event)
        if is_awaited(event):
            break
    return received


def _streamed_so_far(stream: "queue.Queue[dict[str, Any] | None]") -> list[dict[str, Any]]:
    received: list[dict[str, Any]] = []
    while not stream.empty():
        event = stream.get_nowait()
        if event is not None:
            received.append(event)
    return received


def _assert_the_switch_streamed_as_read(
    streamed: list[dict[str, Any]], read: list[dict[str, Any]], switch_id: str, successor_id: str
) -> None:
    """No event of the successor's is streamed before its switch, and from the switch on the stream carries what a
    read of the chat holds, an event streamed twice counted once, as the page keeps it."""
    streamed_ids = [event["event_id"] for event in streamed]
    read_ids = [event["event_id"] for event in read]
    assert switch_id in streamed_ids
    switch_at = streamed_ids.index(switch_id)
    assert [event["event_id"] for event in streamed[:switch_at] if event.get("agent_id") == successor_id] == []
    assert list(dict.fromkeys(streamed_ids[switch_at:])) == read_ids[read_ids.index(switch_id) :]


def test_an_open_stream_gets_a_recurrences_divider_before_the_first_event_of_its_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page streaming the chat while a recurrence starts gets the divider where a read of the chat draws it, before
    the first event of the recurrence's agent, though that agent takes its opening message before the switch to it is
    made."""
    mngr = write_scripted_mngr_binary(tmp_path)
    streamed_chat = _streamed_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat = streamed_chat.chat
    archive = f"rename {chat.chat_id} archived-1-"
    mngr.hold("archive", archive)
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, archive)
        streamed = _streamed_until(streamed_chat.stream, lambda event: event.get("agent_id") != chat.chat_id)
        mngr.release("archive")
        next_id = _started(answer.result(timeout=30)).answer.agent_id
        _wait_until_settled(chat.record_store, chat.chat_id)
        streamed += _streamed_so_far(streamed_chat.stream)
        read = streamed_chat.read()
    finally:
        streamed_chat.state.shutdown()
        pool.shutdown()

    _assert_the_switch_streamed_as_read(streamed, read, agent_switch_event_id(chat.chat_id, 1), next_id)


def test_an_open_stream_gets_a_handoffs_chip_before_the_first_event_of_its_successor(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As for every switch, a page streaming the chat while a user's handoff runs gets the chip where a read of the
    chat draws it, before the first event of the successor, though the successor writes to its transcript before the
    switch to it is made."""
    mngr = write_scripted_mngr_binary(tmp_path)
    streamed_chat = _streamed_chat(broadcaster, tmp_path, monkeypatch, mngr, is_keyed=False)
    chat = streamed_chat.chat
    mngr.hold("create", "create ")
    try:
        chat.manager.begin_handoff(chat.chat_id, _openai_account(), "Carry on", "m-1", HeldSendOrigin.CLIENT)
        _wait_until_logged(mngr, "create ")
        record = chat.record_store.read(chat.chat_id)
        assert record is not None and record.handoff is not None
        successor_id = record.handoff.next_agent_id
        streamed_chat.watch(successor_id)
        streamed_chat.write(successor_id, "successor-starting", "Starting up")
        streamed = _streamed_until(streamed_chat.stream, lambda event: event.get("agent_id") == successor_id)
        mngr.release("create")
        wait_until_true(lambda: _has_settled_on_agents(chat.record_store, chat.chat_id, 2), 5, "the handoff")
        streamed += _streamed_until(streamed_chat.stream, lambda event: event["event_id"] == "turn-m-1-user")
        read = streamed_chat.read()
    finally:
        streamed_chat.state.shutdown()

    _assert_the_switch_streamed_as_read(streamed, read, agent_switch_event_id(chat.chat_id, 1), successor_id)


def test_a_recurrence_undone_before_its_commit_streams_nothing_of_its_next_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call that fails before its commit leaves the chat on its previous recurrence, and a page streaming the chat
    meanwhile is shown nothing of the next agent, as a read of the chat holds nothing of it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    streamed_chat = _streamed_chat(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        taken_prefix="Unknown command: ",
        opening_acceptance_seconds=_STREAMED_WITHIN_SECONDS,
    )
    chat = streamed_chat.chat
    try:
        _failed(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        streamed = _streamed_so_far(streamed_chat.stream)
    finally:
        streamed_chat.state.shutdown()

    (next_id,) = (agent_id for agent_id in streamed_chat.transcripts if agent_id != chat.chat_id)
    assert [event["event_id"] for event in streamed if event.get("agent_id") == next_id] == []


def test_a_codex_ledgers_user_turn_reaches_the_stream_only_once_the_chats_transcript_holds_its_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledger's copy of a user turn goes the way of every streamed event: the chat's agent's is streamed, and
    counted as streamed so its transcript's copy is not streamed again; the next agent's, while the switch to it is
    being made, is neither, so its transcript's copy reaches the stream with the switch."""
    mngr = write_scripted_mngr_binary(tmp_path)
    streamed_chat = _streamed_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat = streamed_chat.chat
    archive = f"rename {chat.chat_id} archived-1-"
    mngr.hold("archive", archive)
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, archive)
        record = chat.record_store.read(chat.chat_id)
        assert record is not None and record.handoff is not None
        next_id = record.handoff.next_agent_id
        for agent_id in (chat.chat_id, next_id):
            chat.manager._broadcast_codex_user_turn(
                agent_id, {"type": "user_message", "event_id": f"ledger-turn-of-{agent_id}", "content": "hi"}
            )
        streamed = _streamed_so_far(streamed_chat.stream)
        mngr.release("archive")
        _started(answer.result(timeout=30))
    finally:
        streamed_chat.state.shutdown()
        pool.shutdown()

    assert [event["event_id"] for event in streamed] == [f"ledger-turn-of-{chat.chat_id}"]
    assert was_live_user_turn_broadcast(chat.chat_id, f"ledger-turn-of-{chat.chat_id}")
    assert not was_live_user_turn_broadcast(next_id, f"ledger-turn-of-{next_id}")


def test_reply_drafts_read_a_next_agent_only_once_the_chats_transcript_holds_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page looking at the chat is shown the reply its agent is writing, and not one the next agent writes while
    the switch to it is made, which would stand above the switch's marker."""
    mngr = write_scripted_mngr_binary(tmp_path)
    streamed_chat = _streamed_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat = streamed_chat.chat
    chat.manager.record_presence(
        chat.chat_id,
        PresenceReport(
            instance_id="page-1", client_id="client-1", state=PresenceState.VISIBLE, is_focused=True, sequence=1
        ),
    )
    archive = f"rename {chat.chat_id} archived-1-"
    mngr.hold("archive", archive)
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, archive)
        read_while_switching = [agent_id for _chat, agent_id, _reader in streamed_chat.state.list_watched_agents()]
        mngr.release("archive")
        next_id = _started(answer.result(timeout=30)).answer.agent_id
        read_once_switched = [agent_id for _chat, agent_id, _reader in streamed_chat.state.list_watched_agents()]
    finally:
        streamed_chat.state.shutdown()
        pool.shutdown()

    assert read_while_switching == [chat.chat_id]
    assert next_id in read_once_switched


def test_a_recurrence_begins_at_the_turn_its_next_agent_took_the_opening_message_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recurrence begins when its agent takes the opening message, so the time of that turn is the record's start
    of the next agent, the key's ``started_at`` and the time on the divider."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = [
        {**genuine_user_turn(call.opening_message, "turn-opening"), "timestamp": _OPENING_TAKEN_AT.isoformat()}
    ]
    state = build_test_state(agent_manager=chat.manager)
    stream = state.event_queues.register(str(chat.chat_id))
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        record = _wait_until_settled(chat.record_store, chat.chat_id)
        broadcast = _streamed_so_far(stream)
    finally:
        state.shutdown()
        chat.manager.stop()

    (switch,) = (event for event in broadcast if event["type"] == AGENT_SWITCH_EVENT_TYPE)
    following = record.agents[-1]
    assert following.agent_id == answer.answer.agent_id
    assert following.started_at == _OPENING_TAKEN_AT
    assert chat.pointer_store.read().chats[_DIGEST_KEY].started_at == _OPENING_TAKEN_AT
    assert switch["recurrence_start"]["started_at"] == _OPENING_TAKEN_AT.isoformat()


def test_a_keys_second_call_broadcasts_the_switch_into_recurrence_2_and_answers_with_that_events_id(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer opens on the event the page draws the recurrence's divider on."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    state = build_test_state(agent_manager=chat.manager)
    stream = state.event_queues.register(str(chat.chat_id))
    try:
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        broadcast = _streamed_so_far(stream)
    finally:
        state.shutdown()
        chat.manager.stop()

    (switch,) = (event for event in broadcast if event["type"] == AGENT_SWITCH_EVENT_TYPE)
    assert switch["recurrence_start"]["recurrence"] == 2
    assert answer.answer.opening_event_id == switch["event_id"]


def test_taking_up_a_chat_stops_its_agent_creates_the_next_delivers_and_archives_with_no_rename_aside(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call goes on as for a key that has a chat, and the routine's agent, which does not hold the name the next
    agent is created under, is not moved aside; the chat is entered as recurrence 1, so the answer is the recurrence 2
    that opens on the switch after it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call(adopt_chat_id=chat.chat_id)
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        chat.manager.stop()

    next_id = started.answer.agent_id
    stop, create, delivery, archive = mngr.lines()
    assert stop == f"stop {_ROUTINE_ID}"
    assert create.split()[:2] == ["create", "Daily-news"] and f"--id {next_id}" in create
    assert delivery == f"deliver {next_id} recurrence-{call.request_id}"
    assert archive.startswith(f"rename {chat.chat_id} archived-1-Daily-news-{chat.chat_id} ")
    assert started.chat_id == chat.chat_id and next_id != chat.chat_id
    assert (started.answer.recurrence, started.answer.is_chat_created) == (2, False)
    assert started.answer.opening_event_id == f"{chat.chat_id}:switch:1"
    assert started.recurrence_id == f"recurrence-{next_id}"


def test_a_chat_taken_up_is_the_keys_on_recurrence_2_and_its_record_closes_the_routines_agent_as_the_first(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key points at the chat taken up, on the recurrence the call started, with the answer kept for a repeat; the
    record closes the routine's agent and lists the next agent as starting fresh."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call(adopt_chat_id=chat.chat_id)
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        record = _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        chat.manager.stop()

    entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    assert entry == RecurringChatEntry(
        chat_id=chat.chat_id,
        recurrence=2,
        started_at=entry.started_at,
        last_request=FinishedRecurrenceRequest(request_id=call.request_id, answer=started.answer),
        in_flight=None,
        abandoned_requests=(),
    )
    previous, following = record.agents
    assert (previous.agent_id, previous.seq, previous.is_fresh_start) == (chat.chat_id, 1, False)
    assert previous.ended_at is not None and previous.archived_name == f"archived-1-Daily-news-{chat.chat_id}"
    assert (following.agent_id, following.seq, following.is_fresh_start) == (started.answer.agent_id, 2, True)
    assert following.ended_at is None and record.handoff is None


def test_the_next_agent_of_a_chat_taken_up_is_created_from_the_recipe_as_the_first_agent_of_recurrence_2(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The routine's agent carries no number, so the next agent is stamped 2, under a recurrence id of its own, from
    the recipe's template and labels."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call(labels={"routine": _ROUTINE_ID, "workspace": "ws-1"}, adopt_chat_id=chat.chat_id)
    try:
        next_id = _started(chat.manager.new_recurrence(_DIGEST_KEY, call)).answer.agent_id
    finally:
        chat.manager.stop()

    create = next(line for line in mngr.lines() if line.startswith("create "))
    argv = create.split()
    assert [argv[i + 1] for i, tok in enumerate(argv) if tok == "--template"] == ["automation"]
    for label in (
        f"routine={_ROUTINE_ID}",
        "workspace=ws-1",
        f"chat_id={chat.chat_id}",
        "chat_seq=2",
        f"recurrence_id=recurrence-{next_id}",
        "recurrence_seq=2",
    ):
        assert f"--label {label}" in create
    assert f"--env MINDS_RECURRENCE_ID=recurrence-{next_id}" in create


def test_the_next_agent_of_a_chat_taken_up_is_named_after_the_chats_title_and_not_the_recipes(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The title is the chat's, which its agent's ``display_name`` carries, and a recipe's title is used only when the
    call creates the chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        started = _started(
            chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(title="Morning digest", adopt_chat_id=chat.chat_id))
        )
        snapshot = chat.manager.get_chat_snapshot(chat.chat_id)
    finally:
        chat.manager.stop()

    create = next(line for line in mngr.lines() if line.startswith("create "))
    assert create.split()[1] == "Daily-news" and f"--label display_name={_ROUTINE_CHAT_TITLE}" in create
    assert (started.name, started.display_name) == ("Daily-news", _ROUTINE_CHAT_TITLE)
    assert snapshot is not None and (snapshot.name, snapshot.title) == ("Daily-news", _ROUTINE_CHAT_TITLE)


def test_a_chat_taken_up_whose_title_another_chat_holds_is_given_the_first_free_number_which_renames_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next agent is named after the chat's title, and when another agent holds that name the chat app adds the
    first free number, as it does when a call creates a chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    seed_agent_state(
        chat.manager, f"agent-{uuid4().hex}", name="Daily-news", labels={"display_name": _ROUTINE_CHAT_TITLE}
    )
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=chat.chat_id)))
        snapshot = chat.manager.get_chat_snapshot(chat.chat_id)
    finally:
        chat.manager.stop()

    create = next(line for line in mngr.lines() if line.startswith("create "))
    assert create.split()[1] == "Daily-news-2" and "--label display_name=Daily news 2" in create
    assert (started.name, started.display_name) == ("Daily-news-2", "Daily news 2")
    assert snapshot is not None and snapshot.title == "Daily news 2"


def test_a_chat_taken_up_whose_agent_holds_its_titles_name_moves_that_agent_aside_and_adds_no_number(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next agent is created under the name the routine's agent holds, which is renamed aside first; its own names
    do not count against the title."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, name="Daily-news")
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=chat.chat_id)))
    finally:
        chat.manager.stop()

    stop, aside, create, _delivery, archive = mngr.lines()
    assert stop == "stop Daily-news"
    assert aside.startswith(f"rename {chat.chat_id} recurrence-swap-")
    assert create.split()[:2] == ["create", "Daily-news"]
    assert archive.startswith(f"rename {chat.chat_id} archived-1-Daily-news-{chat.chat_id} ")
    assert (started.name, started.display_name) == ("Daily-news", _ROUTINE_CHAT_TITLE)


def test_while_a_chat_is_taken_up_the_key_holds_it_on_recurrence_1_with_the_call_in_flight_and_so_does_its_record(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat is entered under the key as recurrence 1 and the call goes on as for a key that has a chat, which
    writes it down in the pointer file and then in the record before anything is touched."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call(adopt_chat_id=chat.chat_id)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        mngr.release("create")
        _started(answer.result(timeout=30))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert (entry.chat_id, entry.recurrence, entry.last_request) == (chat.chat_id, 1, None)
    assert entry.in_flight is not None and entry.in_flight.request_id == call.request_id
    assert record is not None and record.handoff is not None
    assert record.handoff.handoff_id == entry.in_flight.handoff_id
    assert (record.handoff.chat_name, record.handoff.chat_title, record.handoff.is_fresh_start) == (
        "Daily-news",
        _ROUTINE_CHAT_TITLE,
        True,
    )
    assert record.member_agent_ids == (chat.chat_id,)


def test_a_chat_taken_up_whose_agents_carry_numbers_continues_from_the_highest_one_mngr_lists(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat whose key was removed is entered on the highest number among its agents mngr still lists, and its next
    agent is numbered one above it; a member mngr no longer lists, and another chat's agent, count for nothing."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    unlisted_id, active_id = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    chat.record_store.write(
        ChatRecord(
            chat_id=chat.chat_id,
            agents=(
                make_chat_agent_entry(1, chat.chat_id, is_archived=True),
                make_chat_agent_entry(2, unlisted_id, is_archived=True),
                make_chat_agent_entry(3, active_id, is_archived=False, account_id=chat.account_id),
            ),
        )
    )
    chat.manager.refresh_chat_records()
    for agent_id, name, title, number in (
        (chat.chat_id, f"archived-1-Daily-news-{chat.chat_id}", "Daily news (archived 1)", "3"),
        (active_id, "Daily-news", _ROUTINE_CHAT_TITLE, "4"),
    ):
        seed_agent_state(
            chat.manager,
            agent_id,
            name=name,
            labels={
                "display_name": title,
                RECURRENCE_ID_LABEL_KEY: f"recurrence-{agent_id}",
                RECURRENCE_SEQ_LABEL_KEY: number,
            },
        )
    other_id = f"agent-{uuid4().hex}"
    seed_agent_state(
        chat.manager,
        other_id,
        name="Other",
        labels={RECURRENCE_ID_LABEL_KEY: f"recurrence-{other_id}", RECURRENCE_SEQ_LABEL_KEY: "9"},
    )
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=chat.chat_id)))
    finally:
        chat.manager.stop()

    create = next(line for line in mngr.lines() if line.startswith("create "))
    assert "--label recurrence_seq=5" in create
    assert started.answer.recurrence == 5
    assert chat.pointer_store.read().chats[_DIGEST_KEY].recurrence == 5


def test_a_room_named_to_take_up_is_refused_not_adoptable(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only an agent's chat may be taken up, and waiting does not make a room one."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, harness=HarnessType.ROOM)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=chat.chat_id))

    assert refusal.reason is RecurrenceRefusalReason.NOT_ADOPTABLE


def test_the_main_chat_named_to_take_up_is_refused_not_adoptable(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The main chat is the user's, and is not taken up."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    assert chat.manager.make_main_chat(chat.chat_id)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=chat.chat_id))

    assert refusal.reason is RecurrenceRefusalReason.NOT_ADOPTABLE


def test_a_chat_another_key_points_at_named_to_take_up_is_refused_not_adoptable(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat is recurring under one key at most."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(
        broadcaster, tmp_path, monkeypatch, mngr, other_key=RecurringChatKey("routine:evening-digest")
    )

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=chat.chat_id))

    assert refusal.reason is RecurrenceRefusalReason.NOT_ADOPTABLE


def test_an_archived_members_id_named_to_take_up_is_refused_not_adoptable(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An id the chat app knows, but does not list as a chat, names no chat that may be taken up."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    archived_id, active_id = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    chat.record_store.write(
        ChatRecord(
            chat_id=chat.chat_id,
            agents=(
                make_chat_agent_entry(1, chat.chat_id, is_archived=True),
                make_chat_agent_entry(2, archived_id, is_archived=True),
                make_chat_agent_entry(3, active_id, is_archived=False),
            ),
        )
    )
    chat.manager.refresh_chat_records()
    seed_agent_state(chat.manager, archived_id, name=f"archived-2-Daily-news-{archived_id}")
    seed_agent_state(chat.manager, active_id, name="Daily-news", labels={"display_name": _ROUTINE_CHAT_TITLE})

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=ChatId(archived_id)))

    assert refusal.reason is RecurrenceRefusalReason.NOT_ADOPTABLE


@pytest.mark.parametrize("switch", ["handoff-in-flight", "failed-handoff", "rebind-in-flight"])
def test_a_chat_in_a_switch_named_to_take_up_is_refused_converging_even_when_the_call_may_interrupt(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch: str
) -> None:
    """Waiting cures a switch, so the routine asks again and keeps its chat, refused as any chat in a switch is."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    entry = make_chat_agent_entry(1, chat.chat_id, is_archived=False, account_id=chat.account_id)
    match switch:
        case "handoff-in-flight":
            record = ChatRecord(
                chat_id=chat.chat_id,
                agents=(entry,),
                handoff=make_chat_handoff_record(
                    retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.SUMMARIZING
                ),
            )
        case "failed-handoff":
            record = ChatRecord(
                chat_id=chat.chat_id,
                agents=(entry,),
                handoff=make_chat_handoff_record(
                    retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.FAILED
                ),
            )
        case _:
            assert switch == "rebind-in-flight"
            record = ChatRecord(
                chat_id=chat.chat_id, agents=(entry,), rebind=make_chat_rebind_record(agent_id=chat.chat_id)
            )
    chat.record_store.write(record)
    chat.manager.refresh_chat_records()

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(interrupt=True, adopt_chat_id=chat.chat_id))

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING


@pytest.mark.parametrize("case", ["room-that-is-the-main-chat", "working-chat-in-a-handoff"])
def test_a_chat_named_to_take_up_is_refused_for_what_it_is_before_what_it_is_doing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """When several reasons hold, what the chat is comes first, then what it is doing; a room named to take up is
    not_adoptable rather than room."""
    mngr = write_scripted_mngr_binary(tmp_path)
    if case == "room-that-is-the-main-chat":
        chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, harness=HarnessType.ROOM)
        with chat.manager._lock:
            chat.manager._main_chat.write(chat.chat_id)
        expected = RecurrenceRefusalReason.NOT_ADOPTABLE
    else:
        assert case == "working-chat-in-a-handoff"
        chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, activity_state=ActivityState.THINKING)
        chat.record_store.write(
            ChatRecord(
                chat_id=chat.chat_id,
                agents=(make_chat_agent_entry(1, chat.chat_id, is_archived=False, account_id=chat.account_id),),
                handoff=make_chat_handoff_record(
                    retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.DRAINING
                ),
            )
        )
        chat.manager.refresh_chat_records()
        expected = RecurrenceRefusalReason.CONVERGING

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=chat.chat_id))

    assert refusal.reason is expected


def test_a_working_chat_named_to_take_up_is_refused_busy_when_the_call_may_not_interrupt_it(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat taken up is checked as any chat a call replaces the agent of."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, activity_state=ActivityState.THINKING)

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=chat.chat_id))

    assert refusal.reason is RecurrenceRefusalReason.BUSY


def test_a_working_chat_named_to_take_up_by_a_call_that_may_interrupt_it_is_replaced_and_the_answer_says_so(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With ``interrupt`` the routine's busy run is stopped and its chat taken up."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, activity_state=ActivityState.THINKING)
    try:
        started = _started(
            chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(interrupt=True, adopt_chat_id=chat.chat_id))
        )
    finally:
        chat.manager.stop()

    assert started.answer.is_busy_replaced is True and started.chat_id == chat.chat_id
    assert mngr.lines()[0] == f"stop {_ROUTINE_ID}"


def test_a_chat_named_to_take_up_whose_agents_account_was_signed_out_is_refused_signed_out(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next agent runs on the account the chat is on, and the chat app does not fall back."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, is_account_labelled=True)
    delete_account(chat.account_id)
    _signed_in_anthropic_account()

    refusal = _refuse_and_change_nothing(chat, mngr, _digest_call(adopt_chat_id=chat.chat_id))

    assert refusal.reason is RecurrenceRefusalReason.SIGNED_OUT


def test_a_call_naming_no_chat_at_all_to_take_up_creates_the_keys_chat_on_recurrence_1(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A routine passes whatever its state remembers, and a stale id must not fail the run; the argument is ignored and
    the call creates a chat, as for a key that has no chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    gone_id = ChatId(f"agent-{uuid4().hex}")
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=gone_id)))
    finally:
        chat.manager.stop()

    assert started.chat_id not in (gone_id, chat.chat_id)
    assert (started.answer.recurrence, started.answer.is_chat_created) == (1, True)
    assert chat.pointer_store.read().chats[_DIGEST_KEY].chat_id == started.chat_id
    assert not any(line.startswith(("stop ", "rename ")) for line in mngr.lines())


def test_a_call_naming_a_chat_to_take_up_for_a_key_that_has_one_replaces_the_keys_chat_and_leaves_the_other(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The argument applies only when the key has no chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    other_id = ChatId(f"agent-{uuid4().hex}")
    seed_agent_state(
        chat.manager,
        other_id,
        name=_ROUTINE_ID,
        labels={"routine": _ROUTINE_ID, "display_name": _ROUTINE_CHAT_TITLE, "workspace": "ws-1"},
    )
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=other_id)))
        other = chat.manager.get_agent_by_id(other_id)
    finally:
        chat.manager.stop()

    assert (started.chat_id, started.answer.recurrence) == (chat.chat_id, 2)
    assert chat.pointer_store.read().chats[_DIGEST_KEY].chat_id == chat.chat_id
    assert not any(other_id in line or _ROUTINE_ID in line.split()[:2] for line in mngr.lines())
    assert other is not None and other.name == _ROUTINE_ID and other.state == "RUNNING"


def test_a_take_up_whose_next_agent_cannot_be_created_keeps_the_chat_under_the_key_on_recurrence_1(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The routine's agent is stopped under its own name and not archived, the chat stays under the key on the
    recurrence it was entered as with ``failed`` kept, and the next call, which names no chat, stops that agent again
    and replaces it, naming its next agent after the chat's title."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call(adopt_chat_id=chat.chat_id)
    mngr.refuse("create", "create ")
    try:
        failed = _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        routines_agent = chat.manager.get_agent_by_id(chat.chat_id)
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        mngr.stop_refusing("create")
        lines_before = mngr.lines()
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        lines_of_the_following_call = mngr.lines()[len(lines_before) :]
    finally:
        chat.manager.stop()

    assert failed.answer.detail.startswith("The chat's next agent could not be created: ")
    assert [line.split()[0] for line in lines_before] == ["stop", "create", "destroy"]
    assert routines_agent is not None and (routines_agent.name, routines_agent.state) == (_ROUTINE_ID, "STOPPED")
    assert "archived_at" not in routines_agent.labels
    assert (entry.chat_id, entry.recurrence, entry.in_flight) == (chat.chat_id, 1, None)
    assert entry.last_request == FinishedRecurrenceRequest(request_id=call.request_id, answer=failed.answer)
    assert record is not None and record.handoff is None and record.member_agent_ids == (chat.chat_id,)
    assert (following.chat_id, following.answer.recurrence) == (chat.chat_id, 2)
    assert (following.name, following.display_name) == ("Daily-news", _ROUTINE_CHAT_TITLE)
    assert [line.split()[0] for line in lines_of_the_following_call] == ["stop", "create", "deliver", "rename"]


def test_a_failed_take_up_that_moved_the_routines_agent_aside_renames_it_back_to_its_own_name(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The undo renames the previous agent back to the name that agent had."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr, name="Daily-news")
    mngr.refuse("create", "create ")
    try:
        _failed(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=chat.chat_id)))
        routines_agent = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        chat.manager.stop()

    renames = [line for line in mngr.lines() if line.startswith("rename ")]
    assert renames[0].startswith(f"rename {chat.chat_id} recurrence-swap-")
    assert renames[-1] == f"rename {chat.chat_id} Daily-news"
    assert routines_agent is not None and routines_agent.name == "Daily-news"


def test_a_take_up_the_chat_apps_stop_cuts_short_keeps_no_answer_and_its_repeat_after_a_restart_replaces_the_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undo the chat app's own stop caused stores no answer; the chat stays under the key on recurrence 1, so the
    caller's repeat replaces it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call(adopt_chat_id=chat.chat_id)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager._shutdown_event.set()
        mngr.release("create")
        with pytest.raises(RecurrenceInterruptedError):
            answer.result(timeout=30)
    finally:
        pool.shutdown()
        chat.manager.stop()
    entry_after_the_stop = chat.pointer_store.read().chats[_DIGEST_KEY]
    restarted, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=chat.pointer_store,
        chat_record_store=chat.record_store,
    )
    restarted.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: chat.sender.reader(agent_info, _EARLIER_EVENTS[:1]),
            drain_to_composer=lambda agent_info: "",
            deliver=chat.sender.deliver,
        )
    )
    seed_agent_state(
        restarted,
        chat.chat_id,
        name=_ROUTINE_ID,
        state="STOPPED",
        labels={"routine": _ROUTINE_ID, "display_name": _ROUTINE_CHAT_TITLE, "workspace": "ws-1"},
    )
    try:
        repeat = _started(restarted.new_recurrence(_DIGEST_KEY, call))
    finally:
        restarted.stop()

    assert (entry_after_the_stop.chat_id, entry_after_the_stop.recurrence) == (chat.chat_id, 1)
    assert (entry_after_the_stop.in_flight, entry_after_the_stop.last_request) == (None, None)
    assert (repeat.chat_id, repeat.answer.recurrence, repeat.answer.is_chat_created) == (chat.chat_id, 2, False)


def test_a_call_whose_chat_to_take_up_went_away_while_its_account_was_resolved_is_refused_converging(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account was resolved for the chat the call named, which mngr no longer lists by the time the call is taken
    in; the call is asked again, and then finds no chat and creates one on an account checked for that."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    resolved_for = chat.manager.get_agent_by_id(chat.chat_id)
    assert resolved_for is not None
    chat.manager.remove_agent(chat.chat_id)
    call = _digest_call(adopt_chat_id=chat.chat_id)
    try:
        refusal = _refused(_admit_against(chat, call, resolved_for, resolve_account(chat.account_id)))
    finally:
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert chat.pointer_store.read().chats == {} and mngr.lines() == []


def test_a_chat_only_its_record_names_named_to_take_up_is_refused_not_adoptable_and_creates_no_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether a named chat is gone is decided on the chat app's own view, which holds its records; a chat whose agents
    mngr no longer lists is known, so it is no chat to create in its place, and it is not listed, so it may not be
    taken up."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _chat_to_take_up(broadcaster, tmp_path, monkeypatch, mngr)
    recorded_id = ChatId(f"agent-{uuid4().hex}")
    record = ChatRecord(
        chat_id=recorded_id,
        agents=(
            make_chat_agent_entry(1, recorded_id, is_archived=True),
            make_chat_agent_entry(2, f"agent-{uuid4().hex}", is_archived=False),
        ),
    )
    chat.record_store.write(record)
    chat.manager.refresh_chat_records()
    pointer_file_before = chat.pointer_store.read()
    try:
        refusal = _refused(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(adopt_chat_id=recorded_id)))
    finally:
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.NOT_ADOPTABLE
    assert chat.pointer_store.read() == pointer_file_before and chat.record_store.read(recorded_id) == record
    assert mngr.lines() == []


def _key_whose_chat_is_gone(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr_binary: str,
    listing_of: Callable[[ChatId], Sequence[AgentInfo]] = lambda _chat_id: (),
) -> tuple[AgentManager, WriteLimitedRecurringChatsStore, ChatId]:
    """A key on its chat's recurrence 3, started by ``_DIGEST_FIRST_REQUEST_ID``, whose chat's agents were destroyed
    with mngr directly: the manager, which has read mngr's agents, tracks none of them, and a fresh listing shows
    what ``listing_of`` gives for the chat. With it, the pointer file and the chat's id."""
    gone_chat_id = ChatId(f"agent-{uuid4().hex}")
    entry = RecurringChatEntry(
        chat_id=gone_chat_id,
        recurrence=3,
        started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        last_request=FinishedRecurrenceRequest(
            request_id=_DIGEST_FIRST_REQUEST_ID,
            answer=StartedRecurrenceAnswer(
                outcome=RecurrenceOutcome.STARTED,
                agent_id=f"agent-{uuid4().hex}",
                recurrence=3,
                is_chat_created=False,
                is_busy_replaced=False,
                opening_event_id=f"{gone_chat_id}:switch:2",
            ),
        ),
        in_flight=None,
        abandoned_requests=(),
    )
    store = WriteLimitedRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={_DIGEST_KEY: entry}), writes_left=_WRITES_ENOUGH_FOR_ANY_TEST
    )
    manager, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr_binary,
        store=store,
        agent_lister=lambda: list(listing_of(gone_chat_id)),
    )
    manager.note_agent_list_known()
    return manager, store, gone_chat_id


def _listing_of_another_agent_of_the_chat(tmp_path: Path) -> Callable[[ChatId], Sequence[AgentInfo]]:
    """A fresh listing that shows an agent labelled as the chat's, but not the agent the chat runs on."""
    other_id = f"agent-{uuid4().hex}"

    def listing_of(chat_id: ChatId) -> Sequence[AgentInfo]:
        return (
            AgentInfo(
                id=other_id,
                name="Morning-digest",
                state="STOPPED",
                agent_state_dir=tmp_path / "agents" / other_id,
                claude_config_dir=tmp_path / "claude_config",
                labels={"chat_id": chat_id},
            ),
        )

    return listing_of


# How a fresh listing shows a key's chat whose active agent no longer exists: one rule covers both.
_ACTIVE_AGENT_GONE_LISTINGS: Final[dict[str, Callable[[Path], Callable[[ChatId], Sequence[AgentInfo]]]]] = {
    "no agent of the chat listed": lambda tmp_path: lambda chat_id: (),
    "another agent of the chat listed": _listing_of_another_agent_of_the_chat,
}


@pytest.mark.parametrize("listing", list(_ACTIVE_AGENT_GONE_LISTINGS))
def test_a_call_for_a_key_whose_chat_is_gone_drops_its_entry_and_creates_a_chat_on_recurrence_1(
    listing: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once a fresh listing does not show the agent the key's chat runs on, the key points at nothing, whether or not
    other agents of the chat are listed: a recurring chat keeps no settings of its own, so with its active agent gone
    there is no chat to go on with. The call is a key's first, and the old chat is left as it is."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, gone_chat_id = _key_whose_chat_is_gone(
        broadcaster, tmp_path, monkeypatch, mngr_binary, listing_of=_ACTIVE_AGENT_GONE_LISTINGS[listing](tmp_path)
    )
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        manager.stop()

    assert answer.chat_id != gone_chat_id
    assert (answer.answer.recurrence, answer.answer.is_chat_created) == (1, True)
    entry = store.read().chats[_DIGEST_KEY]
    assert (entry.chat_id, entry.recurrence) == (answer.chat_id, 1)
    assert [line.split()[0] for line in argv_log.read_text().splitlines()] == ["create"]


def _listing_of_the_chats_own_agent(tmp_path: Path) -> Callable[[ChatId], Sequence[AgentInfo]]:
    """A fresh listing that shows the chat's first agent, which a chat of one agent runs on."""

    def listing_of(chat_id: ChatId) -> Sequence[AgentInfo]:
        return (
            AgentInfo(
                id=str(chat_id),
                name="Morning-digest",
                state="STOPPED",
                agent_state_dir=tmp_path / "agents" / chat_id,
                claude_config_dir=tmp_path / "claude_config",
            ),
        )

    return listing_of


def test_a_call_whose_chats_active_agent_mngr_lists_but_the_chat_app_does_not_track_is_told_to_ask_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh listing shows the chat's active agent, so only the chat app's view lags mngr: nothing is touched, and
    the caller is told to ask again, as before mngr's agents are read, rather than that the call failed."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, _chat_id = _key_whose_chat_is_gone(
        broadcaster, tmp_path, monkeypatch, mngr_binary, listing_of=_listing_of_the_chats_own_agent(tmp_path)
    )
    entry_before = store.read().chats[_DIGEST_KEY]
    try:
        with pytest.raises(RecurrenceNotReadyError):
            manager.new_recurrence(_DIGEST_KEY, _digest_call())
    finally:
        manager.stop()

    assert store.read().chats[_DIGEST_KEY] == entry_before and not argv_log.exists()


@pytest.mark.parametrize("is_repeat", [False, True])
def test_a_call_whose_chats_agent_the_chat_app_does_not_track_is_told_to_ask_again_while_mngr_cannot_be_listed(
    is_repeat: bool, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no fresh listing, a chat whose active agent the chat app does not track cannot be told from one whose
    view only lags mngr, so a call and a repeat alike touch nothing, and their callers ask again."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)

    def listing_of(_chat_id: ChatId) -> Sequence[AgentInfo]:
        raise OSError("mngr did not answer")

    manager, store, _chat_id = _key_whose_chat_is_gone(
        broadcaster, tmp_path, monkeypatch, mngr_binary, listing_of=listing_of
    )
    entry_before = store.read().chats[_DIGEST_KEY]
    try:
        with pytest.raises(RecurrenceNotReadyError):
            manager.new_recurrence(
                _DIGEST_KEY, _digest_call(request_id=_DIGEST_FIRST_REQUEST_ID if is_repeat else None)
            )
    finally:
        manager.stop()

    assert store.read().chats[_DIGEST_KEY] == entry_before and not argv_log.exists()


def test_a_repeat_of_a_started_call_whose_agent_mngr_lists_but_the_chat_app_does_not_track_gets_the_answer_it_got(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the chat app's view lags mngr, which lists the agent the call started, so a repeat gets the answer the call
    got, from what the key keeps of it, names included, and starts nothing."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    listing: list[AgentInfo] = []
    manager, store = _recurrence_manager(
        broadcaster, tmp_path, monkeypatch, mngr_binary, agent_lister=lambda: list(listing)
    )
    call = _digest_call()
    try:
        answer = _started(manager.new_recurrence(_DIGEST_KEY, call))
        agent_info = manager.get_agent_info_by_id(answer.answer.agent_id)
        assert agent_info is not None
        listing.append(agent_info)
        manager.remove_agent(answer.answer.agent_id)
        manager.note_agent_list_known()
        file_after_the_call = store.read()
        answer_to_the_repeat = manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        manager.stop()

    assert answer_to_the_repeat == answer
    assert store.read() == file_after_the_call
    (create_line,) = argv_log.read_text().splitlines()
    assert create_line.startswith("create ")


@pytest.mark.parametrize("listing", list(_ACTIVE_AGENT_GONE_LISTINGS))
def test_a_repeat_of_the_last_request_of_a_key_whose_chat_is_gone_fails_stores_nothing_and_drops_the_entry(
    listing: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeat starts nothing, and its caller hears that the chat its run started in is gone; the next request creates
    a chat."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, gone_chat_id = _key_whose_chat_is_gone(
        broadcaster, tmp_path, monkeypatch, mngr_binary, listing_of=_ACTIVE_AGENT_GONE_LISTINGS[listing](tmp_path)
    )
    try:
        answer = _failed(manager.new_recurrence(_DIGEST_KEY, _digest_call(request_id=_DIGEST_FIRST_REQUEST_ID)))
    finally:
        manager.stop()

    assert answer.answer.detail == f"The chat {gone_chat_id} of the recurring chat {_DIGEST_KEY} is gone"
    assert store.read().chats == {} and not argv_log.exists()


def test_a_repeat_whose_kept_answer_has_no_names_while_the_chat_app_does_not_track_its_listed_agent_is_told_to_ask_again(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat that is not gone keeps its key. A started answer kept with no names has none to be given under while the
    chat app does not track the agent mngr lists, so the caller asks again, and is not told the call failed."""
    mngr_binary, argv_log = write_recording_mngr_binary(tmp_path)
    manager, store, _chat_id = _key_whose_chat_is_gone(
        broadcaster, tmp_path, monkeypatch, mngr_binary, listing_of=_listing_of_the_chats_own_agent(tmp_path)
    )
    entry_before = store.read().chats[_DIGEST_KEY]
    try:
        with pytest.raises(RecurrenceNotReadyError):
            manager.new_recurrence(_DIGEST_KEY, _digest_call(request_id=_DIGEST_FIRST_REQUEST_ID))
    finally:
        manager.stop()

    assert store.read().chats[_DIGEST_KEY] == entry_before and not argv_log.exists()


def test_a_keys_first_call_whose_chat_was_deleted_once_its_agent_took_the_opening_message_fails_and_keeps_no_entry(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat deleted during its call leaves the call ``failed``, with nothing stored, so the next call
    creates a chat; at the close there is no agent left to name in a ``started`` answer."""
    mngr_binary, _argv_log = write_recording_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr_binary)
    call = _digest_call()
    try:
        with manager._lock:
            admission = manager._admit_recurrence_call_locked(_DIGEST_KEY, call, None, None, None, None)
        chat_id = admission.chat_id_to_create
        assert chat_id is not None
        manager._close_started_recurrence(_DIGEST_KEY, call.request_id, chat_id, _OPENING_TAKEN_AT)
        answer = _failed(admission.answer.result(timeout=5))
    finally:
        manager.stop()

    assert answer.answer.detail == "The chat was deleted while its recurrence was starting."
    assert store.read().chats == {}


def test_removing_a_key_while_this_process_runs_a_call_for_it_is_refused_converging_and_keeps_the_entry(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call in flight owns the key until it ends."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("create", "create ")
    pool, in_flight = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        refusal = chat.manager.remove_recurring_chat_key(_DIGEST_KEY)
        entry = chat.pointer_store.read().chats.get(_DIGEST_KEY)
        mngr.release("create")
        _started(in_flight.result(timeout=30))
    finally:
        pool.shutdown(wait=False)
        chat.manager.stop()

    assert refusal is not None and refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert entry is not None and entry.in_flight is not None


def test_removing_a_key_whose_undo_is_stuck_is_refused_converging_and_keeps_the_entry(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is left to undo is the key's next call's to finish."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, _call, _failed_answer = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    entry_before = chat.pointer_store.read().chats[_DIGEST_KEY]
    try:
        refusal = chat.manager.remove_recurring_chat_key(_DIGEST_KEY)
    finally:
        chat.manager.stop()

    assert refusal is not None and refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert chat.pointer_store.read().chats[_DIGEST_KEY] == entry_before


def test_deleting_a_recurring_chat_drops_its_key_so_the_next_call_creates_a_chat_on_recurrence_1(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat app drops the key's entry as part of deleting the chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        chat.manager.destroy_chat(chat.chat_id)
        entries_after_the_delete = dict(chat.pointer_store.read().chats)
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert entries_after_the_delete == {}
    assert answer.chat_id != chat.chat_id
    assert (answer.answer.recurrence, answer.answer.is_chat_created) == (1, True)


def test_deleting_a_recurring_chat_whose_undo_is_stuck_drops_the_undo_with_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is left to undo was the deleted chat's, so the key's next call, which creates a chat, touches none of its
    agents."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, _call, _failed_answer = _recurring_chat_with_a_stuck_undo(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.stop_refusing("back")
    mngr.stop_refusing("create")
    try:
        chat.manager.destroy_chat(chat.chat_id)
        calls_before = len(mngr.lines())
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert (answer.answer.recurrence, answer.answer.is_chat_created) == (1, True)
    assert [line for line in mngr.lines()[calls_before:] if chat.chat_id in line] == []


def test_a_recurring_chat_cannot_be_made_the_main_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat app keeps the main chat awake, and a recurring chat is the first the memory guard is told to take."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.manager.note_agent_list_known()
    try:
        is_made_main = chat.manager.make_main_chat(chat.chat_id)
        main_chat_id = chat.manager.get_main_chat_id()
    finally:
        chat.manager.stop()

    assert not is_made_main and main_chat_id is None


def test_a_keys_first_chat_while_it_is_created_cannot_be_made_the_main_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat is listed as any chat being created is, and is recurring from its first moment."""
    mngr = write_scripted_mngr_binary(tmp_path)
    manager, store = _recurrence_manager(broadcaster, tmp_path, monkeypatch, mngr.binary)
    mngr.hold("create", "create ")
    pool = ThreadPoolExecutor(max_workers=1)
    in_flight = pool.submit(manager.new_recurrence, _DIGEST_KEY, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        chat_id = store.read().chats[_DIGEST_KEY].chat_id
        is_made_main = manager.make_main_chat(chat_id)
        mngr.release("create")
        _started(in_flight.result(timeout=30))
    finally:
        pool.shutdown(wait=False)
        manager.stop()

    assert not is_made_main


def test_when_the_main_chat_is_gone_the_chat_app_does_not_choose_a_recurring_chat_in_its_place(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat app passes over recurring chats as it passes over a chat another agent started."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    ordinary_id = ChatId(f"agent-{uuid4().hex}")
    seed_agent_state(chat.manager, ordinary_id, name="Trip-planning", labels={"user_created": "true"})
    chat.manager.note_agent_list_known()
    try:
        assert chat.manager.make_main_chat(ordinary_id)
        chat.manager.remove_agent(ordinary_id)
        main_chat_id = chat.manager.get_main_chat_id()
    finally:
        chat.manager.stop()

    assert main_chat_id is None


class _RunnerEndingLog(BackgroundTaskReader):
    """A background task reader whose ending of a chat's runners signals nothing: it is logged among the stand-in
    mngr's calls as ``end-runners <chat id>``, and raises ``OSError`` while ``is_refusing`` is set."""

    model_config = {"arbitrary_types_allowed": True}

    mngr: ScriptedMngr
    is_refusing: threading.Event = Field(default_factory=threading.Event)

    def end_runners(self, chat_id: ChatId) -> tuple[BackgroundTask, ...]:
        self.mngr.note(f"end-runners {chat_id}")
        if self.is_refusing.is_set():
            raise OSError(f"the test cannot list the background tasks of chat {chat_id}")
        return ()


def _runner_ending_log(tmp_path: Path, mngr: ScriptedMngr) -> _RunnerEndingLog:
    return _RunnerEndingLog(root=tmp_path / "background_tasks", mngr=mngr)


def test_a_recurrence_ends_the_chats_runners_before_and_after_it_stops_the_previous_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's background tasks are ended before the stop, so none reports into the next recurrence, and again after
    it, for one started in between; all before the previous agent is moved aside."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, background_tasks=_runner_ending_log(tmp_path, mngr)
    )
    try:
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    before, stop, after, aside = mngr.lines()[:4]
    assert (before, stop, after) == (
        f"end-runners {chat.chat_id}",
        f"stop {_DIGEST_CHAT_NAME}",
        f"end-runners {chat.chat_id}",
    )
    assert aside.startswith(f"rename {chat.chat_id} recurrence-swap-")


@pytest.mark.parametrize("is_after_the_stop", [False, True])
def test_a_recurrence_whose_runners_cannot_be_ended_fails_naming_that_step_is_undone_and_the_next_call_goes_ahead(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_after_the_stop: bool
) -> None:
    """A runner that may still run would report into the next recurrence, so the call fails, is undone, and the chat
    stays on its previous recurrence, stopped once the stop has run."""
    mngr = write_scripted_mngr_binary(tmp_path)
    runners = _runner_ending_log(tmp_path, mngr)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, background_tasks=runners)
    call = _digest_call()
    if is_after_the_stop:
        mngr.hold("stop", "stop ")
    else:
        runners.is_refusing.set()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        if is_after_the_stop:
            _wait_until_logged(mngr, "stop ")
            runners.is_refusing.set()
            mngr.release("stop")
        failed = _failed(answer.result(timeout=30))
        lines_after_the_call = mngr.lines()
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
        record = chat.record_store.read(chat.chat_id)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
        runners.is_refusing.clear()
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert failed.answer.detail.startswith("The chat's background tasks could not be ended: ")
    assert (f"stop {_DIGEST_CHAT_NAME}" in lines_after_the_call) is is_after_the_stop
    assert not any(line.startswith(("rename ", "create ")) for line in lines_after_the_call)
    assert entry.recurrence == 1 and entry.in_flight is None
    assert entry.last_request == FinishedRecurrenceRequest(request_id=call.request_id, answer=failed.answer)
    assert record is not None and record.handoff is None and record.member_agent_ids == (chat.chat_id,)
    assert previous is not None and previous.state == ("STOPPED" if is_after_the_stop else "RUNNING")
    assert following.answer.recurrence == 2


_HELD_REPORT_TEXT: Final[str] = (
    "<background-task-report>\n<summary>nightly export finished (exit 0)</summary>\n"
    "wrote 7193 rows\n</background-task-report>"
)


def test_a_background_tasks_report_held_during_a_recurrence_reaches_no_agent_and_a_message_held_beside_it_does(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A report held during the call is the previous recurrence's task's, so the commit's delivery of the held sends
    drops it; a person's message held beside it reaches the next agent."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(chat.chat_id, "r-held", _HELD_REPORT_TEXT, HeldSendOrigin.SCRIPT)
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        mngr.release("create")
        started = _started(answer.result(timeout=30))
        record = _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    next_id = started.answer.agent_id
    held_deliveries = [line for line in mngr.lines() if line.startswith("deliver ") and "recurrence-" not in line]
    assert held_deliveries == [f"deliver {next_id} m-held"]
    assert record.handoff is None


def test_a_background_tasks_report_held_during_a_recurrence_that_fails_reaches_the_previous_agent_with_the_rest(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat stays on its previous recurrence, whose task the report is, so the undo hands it to the previous agent
    with the message held beside it, in the order they came."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("cause", "create ")
    mngr.hold("stop", "stop ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "stop ")
        chat.manager.hold_send(chat.chat_id, "r-held", _HELD_REPORT_TEXT, HeldSendOrigin.SCRIPT)
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        mngr.release("stop")
        _failed(answer.result(timeout=30))
    finally:
        pool.shutdown()
        chat.manager.stop()

    deliveries = [line for line in mngr.lines() if line.startswith("deliver ")]
    assert deliveries == [f"deliver {chat.chat_id} r-held", f"deliver {chat.chat_id} m-held"]


def _seed_worker(manager: AgentManager, lead_id: str) -> tuple[str, str]:
    """A running worker the agent ``lead_id`` launched, as the launch-task skill labels it; its id and its name."""
    worker_id = f"agent-{uuid4().hex}"
    name = f"worker-{worker_id[-12:]}"
    seed_agent_state(manager, worker_id, name=name, labels={"lead_agent": lead_id, "agent_created": "true"})
    return worker_id, name


def test_after_a_recurrence_the_workers_its_previous_agents_launched_are_stopped_deepest_first_after_the_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The workers whose lead is an archived agent of the chat are stopped, each after the workers it launched, once
    the call is answered and after the held sends and the window; a worker another chat's agent launched is left
    alone."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, _shell = _reactor_over_one_client()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, auto_open=reactor)
    worker_id, worker = _seed_worker(chat.manager, chat.chat_id)
    _deeper_worker_id, deeper_worker = _seed_worker(chat.manager, worker_id)
    _other_chats_worker_id, other_chats_worker = _seed_worker(chat.manager, f"agent-{uuid4().hex}")
    chat.sender.gated_message_ids.add("m-held")
    mngr.hold("create", "create ")
    mngr.hold("workers", f"stop {deeper_worker}")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        mngr.release("create")
        started = _started(answer.result(timeout=30))
        is_owed_before_the_held_sends = chat.chat_id in reactor.pending_chat_ids()
        chat.sender.gate.set()
        _wait_until_logged(mngr, f"stop {deeper_worker}")
        is_owed_before_the_workers = chat.chat_id in reactor.pending_chat_ids()
        mngr.release("workers")
        _wait_until_logged(mngr, f"stop {worker}")
    finally:
        pool.shutdown()
        chat.manager.stop()

    lines = mngr.lines()
    held_delivery = lines.index(f"deliver {started.answer.agent_id} m-held")
    assert held_delivery < lines.index(f"stop {deeper_worker}") < lines.index(f"stop {worker}")
    assert not is_owed_before_the_held_sends and is_owed_before_the_workers
    assert f"stop {other_chats_worker}" not in lines


def test_a_worker_whose_stop_fails_after_a_recurrence_is_logged_and_the_rest_of_the_work_goes_on(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    """Nothing after the commit can fail the call; a worker mngr will not stop is logged, and the workers after it are
    still stopped, and pruning still runs."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, kept_recurrences=0)
    worker_id, worker = _seed_worker(chat.manager, chat.chat_id)
    deeper_worker_id, deeper_worker = _seed_worker(chat.manager, worker_id)
    mngr.refuse("worker", f"stop {deeper_worker}")
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_logged(mngr, "destroy ")
        record = _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        chat.manager.stop()

    lines = mngr.lines()
    assert lines.index(f"stop {deeper_worker}") < lines.index(f"stop {worker}")
    assert lines.index(f"stop {worker}") < lines.index(f"destroy {chat.chat_id} --force")
    assert any(line.startswith("WARNING") and deeper_worker_id in line for line in loguru_records)
    assert record.member_agent_ids == (chat.chat_id, started.answer.agent_id)
    assert chat.pointer_store.read().chats[_DIGEST_KEY].in_flight is None


class _TranscriptsWithPendingRequests(MutableModel):
    """The handoff capabilities' watcher, standing in for the app state's: building an agent's watcher folds the
    permission requests its transcript leaves pending, as the app state's fold of a new watcher's backlog does.
    Each agent it was asked to watch is written down. The transcript is the one the sender's sends wrote."""

    model_config = {"arbitrary_types_allowed": True}

    manager: AgentManager
    sender: _LoggingSender
    pending_ids_by_agent_id: dict[str, set[str]] = Field(default_factory=dict)
    watched_agent_ids: list[str] = Field(default_factory=list)

    def ensure_watcher(self, agent_info: AgentInfo) -> EventsReader:
        self.watched_agent_ids.append(agent_info.id)
        pending_ids = self.pending_ids_by_agent_id.get(agent_info.id, set())
        with self.manager._lock:
            self.manager._pending_permission_ids_by_agent.setdefault(agent_info.id, set()).update(pending_ids)
        return self.sender.reader(agent_info, _EARLIER_EVENTS)


def _watch_transcripts_with_pending_requests(chat: _RecurringChat) -> _TranscriptsWithPendingRequests:
    transcripts = _TranscriptsWithPendingRequests(manager=chat.manager, sender=chat.sender)
    chat.manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=transcripts.ensure_watcher,
            drain_to_composer=lambda agent_info: "",
            deliver=chat.sender.deliver,
        )
    )
    return transcripts


def _hand_off_inside_the_recurrence(chat: _RecurringChat) -> str:
    """A user's handoff of the chat's agent to another, inside its recurrence; the agent it moved to."""
    chat.manager.begin_handoff(chat.chat_id, _openai_account(), "Carry on", uuid4().hex, HeldSendOrigin.CLIENT)
    wait_until_true(lambda: _has_settled_on_agents(chat.record_store, chat.chat_id, 2), 5, "the user's handoff")
    record = chat.record_store.read(chat.chat_id)
    assert record is not None
    return record.agents[-1].agent_id


def test_a_recurrence_notes_the_permission_requests_every_agent_of_the_previous_recurrence_left_pending(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request filed by an agent the user then handed off inside the recurrence is the recurrence's too, and is known
    only once that agent's transcript is read, which the commit does first."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    transcripts = _watch_transcripts_with_pending_requests(chat)
    handed_off_request_id, active_request_id = f"perm-{uuid4().hex}", f"perm-{uuid4().hex}"
    try:
        handed_off_to = _hand_off_inside_the_recurrence(chat)
        transcripts.pending_ids_by_agent_id[chat.chat_id] = {handed_off_request_id}
        with chat.manager._lock:
            chat.manager._pending_permission_ids_by_agent[handed_off_to] = {active_request_id}
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call(interrupt=True)))
    finally:
        chat.manager.stop()

    abandoned = chat.pointer_store.read().chats[_DIGEST_KEY].abandoned_requests
    assert sorted(abandoned) == sorted((handed_off_request_id, active_request_id))


def _read_secret_requests_from(chat: _RecurringChat) -> SecretRequestStore:
    """A store of secret requests the chat's manager reads the pending ones of, as the composition root wires it."""
    store = build_temporary_secret_request_store()
    chat.manager.set_pending_secret_request_ids_reader(
        lambda chat_id: tuple(request.request_id for request in store.pending_requests(str(chat_id)))
    )
    return store


def test_a_recurrence_notes_the_secret_requests_pending_once_its_previous_agent_is_stopped_and_none_filed_after(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The secret requests noted are those pending once the previous agent is stopped; a request the next agent files
    before the commit is its own, and is not dropped later."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    secret_requests = _read_secret_requests_from(chat)
    filed_before = secret_requests.file_request(chat.chat_id, "weather", ["WEATHER_TOKEN"], "to read the forecast")
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        filed_after = secret_requests.file_request(chat.chat_id, "mail", ["MAIL_TOKEN"], "to read the inbox")
        mngr.release("create")
        _started(answer.result(timeout=30))
    finally:
        pool.shutdown()
        chat.manager.stop()

    abandoned = chat.pointer_store.read().chats[_DIGEST_KEY].abandoned_requests
    assert filed_before.request.request_id in abandoned
    assert filed_after.request.request_id not in abandoned


def test_a_recurrence_writes_what_was_pending_at_the_stop_into_its_call_and_its_commit_notes_that_and_nothing_else(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a commit abandons is decided when the previous agent is stopped. The previous recurrence's pending
    permission requests and the chat's pending secret requests are written into the call in flight then, and the commit
    notes exactly those: a request the chat app learns of after the stop is not abandoned."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    secret_requests = _read_secret_requests_from(chat)
    permission_at_the_stop, permission_after = f"perm-{uuid4().hex}", f"perm-{uuid4().hex}"
    with chat.manager._lock:
        chat.manager._pending_permission_ids_by_agent[chat.chat_id] = {permission_at_the_stop}
    secret_at_the_stop = secret_requests.file_request(chat.chat_id, "weather", ["WEATHER_TOKEN"], "to read the news")
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call(interrupt=True))
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        secret_requests.file_request(chat.chat_id, "mail", ["MAIL_TOKEN"], "to read the inbox")
        with chat.manager._lock:
            chat.manager._pending_permission_ids_by_agent[chat.chat_id] = {permission_at_the_stop, permission_after}
        mngr.release("create")
        _started(answer.result(timeout=30))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert in_flight is not None
    assert in_flight.abandoned_requests == (permission_at_the_stop, secret_at_the_stop.request.request_id)
    assert chat.pointer_store.read().chats[_DIGEST_KEY].abandoned_requests == in_flight.abandoned_requests


def test_the_requests_a_commit_that_could_not_write_the_record_abandons_are_noted_at_once_and_stay_noted(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recurrence has started, so the requests its call abandons are in the key's list from then on, though the
    commit is unfinished and the entry in flight: a late answer must not reach the new agent while the commit waits.
    The settle of the key's next call, which finishes the commit, leaves them listed once."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    request_id = f"perm-{uuid4().hex}"
    with chat.manager._lock:
        chat.manager._pending_permission_ids_by_agent[chat.chat_id] = {request_id}
    mngr.hold("archive", f"rename {chat.chat_id} archived-1-")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call(interrupt=True))
    try:
        _wait_until_logged(mngr, f"rename {chat.chat_id} archived-1-")
        record_store.is_refusing = True
        mngr.release("archive")
        _started(answer.result(timeout=30))
        abandoned_while_unwritten = chat.pointer_store.read().chats[_DIGEST_KEY].abandoned_requests
        record_store.is_refusing = False
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert abandoned_while_unwritten == (request_id,)
    assert chat.pointer_store.read().chats[_DIGEST_KEY].abandoned_requests == (request_id,)


def test_a_commit_that_could_not_write_the_record_is_finished_with_the_time_its_agent_took_the_opening_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key's next call finishes the commit, and the record's start of the next agent, which the divider shows, is
    when that agent took its opening message, not when the commit was finished."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = [
        {**genuine_user_turn(call.opening_message, "turn-opening"), "timestamp": _OPENING_TAKEN_AT.isoformat()}
    ]
    mngr.hold("archive", f"rename {chat.chat_id} archived-1-")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, f"rename {chat.chat_id} archived-1-")
        record_store.is_refusing = True
        mngr.release("archive")
        started = _started(answer.result(timeout=30))
        record_store.is_refusing = False
        _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = record_store.read(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert record is not None
    (entry,) = (entry for entry in record.agents if entry.agent_id == started.answer.agent_id)
    assert entry.started_at == _OPENING_TAKEN_AT


def _permission_answer(request_id: str) -> str:
    """The desktop app's notice that the user answered a permission request."""
    return f"Your permission request for GitHub was granted. (resolution: granted, request_id: {request_id})"


def test_a_late_answer_held_during_the_recurrence_that_abandons_its_request_is_dropped_where_the_held_sends_go(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user answers while the call that replaces the asking run is in flight; the answer is held, the commit notes
    the request as abandoned, and the handover of the held sends drops the answer, which reaches no agent, and lets the
    request leave the list. A message held beside it is delivered."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    request_id = f"perm-{uuid4().hex}"
    with chat.manager._lock:
        chat.manager._pending_permission_ids_by_agent[chat.chat_id] = {request_id}
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call(interrupt=True))
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(chat.chat_id, "m-answer", _permission_answer(request_id), HeldSendOrigin.SCRIPT)
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        mngr.release("create")
        started = _started(answer.result(timeout=30))
        _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    held_deliveries = [line for line in mngr.lines() if line.startswith("deliver ") and "recurrence-" not in line]
    assert held_deliveries == [f"deliver {started.answer.agent_id} m-held"]
    assert chat.pointer_store.read().chats[_DIGEST_KEY].abandoned_requests == ()


@pytest.mark.parametrize("is_keyed", [False, True], ids=["ordinary-chat", "inside-a-recurrence"])
def test_the_answer_to_a_request_left_pending_across_a_users_handoff_reaches_the_agent_the_chat_moved_to(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_keyed: bool
) -> None:
    """A switch the user makes, in any chat and inside a recurrence too, abandons no request; the answer, held while
    the chat moves, follows it to the next agent as in any switch."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, is_keyed=is_keyed)
    mngr.hold("create", "create ")
    try:
        chat.manager.begin_handoff(chat.chat_id, _openai_account(), "Carry on", uuid4().hex, HeldSendOrigin.CLIENT)
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(
            chat.chat_id, "m-answer", _permission_answer(f"perm-{uuid4().hex}"), HeldSendOrigin.SCRIPT
        )
        mngr.release("create")
        wait_until_true(lambda: _has_settled_on_agents(chat.record_store, chat.chat_id, 2), 5, "the user's handoff")
    finally:
        chat.manager.stop()

    record = chat.record_store.read(chat.chat_id)
    assert record is not None
    assert f"deliver {record.agents[-1].agent_id} m-answer" in mngr.lines()


def _keyed_entry(chat_id: ChatId) -> RecurringChatEntry:
    return RecurringChatEntry(
        chat_id=chat_id,
        recurrence=1,
        started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        last_request=None,
        in_flight=None,
        abandoned_requests=(),
    )


def test_the_idle_recurring_chats_are_the_keyed_chats_whose_status_the_chat_list_reports_as_idle(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """A chat is idle when its status word is "idle", as every chat's status is answered, trusted as it is; a working,
    background, attention, stopped or converging chat is not idle, and the set holds no ordinary chat."""
    idle, working, background, attention, stopped, converging, ordinary = (
        ChatId(f"agent-{uuid4().hex}") for _ in range(7)
    )
    record_store = InMemoryChatRecordStore()
    record_store.write(
        ChatRecord(
            chat_id=converging,
            agents=(make_chat_agent_entry(1, converging, is_archived=False),),
            handoff=make_chat_handoff_record(retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}"),
        )
    )
    keyed = (idle, working, background, attention, stopped, converging)
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(
            chats={RecurringChatKey(f"routine:r{index}"): _keyed_entry(chat_id) for index, chat_id in enumerate(keyed)}
        )
    )
    manager = AgentManager.build(
        broadcaster,
        chat_files_root=tmp_path / "chats",
        chat_record_store=record_store,
        recurring_chats_store=pointer_store,
    )
    for chat_id in (idle, background, attention, converging, ordinary):
        seed_agent_state(manager, chat_id, name=f"Chat-{chat_id[-6:]}")
    seed_agent_state(manager, working, name="Chat-working", activity_state=ActivityState.THINKING)
    seed_agent_state(manager, stopped, name="Chat-stopped", state="STOPPED")
    with manager._lock:
        manager._pending_permission_ids_by_agent[attention] = {f"perm-{uuid4().hex}"}
        manager._background_tasks_by_chat[background] = (
            BackgroundTask(
                source=TaskSource.RUN_IN_BACKGROUND,
                id="t-1",
                description="nightly export",
                started_at="2026-11-30T09:00:00+00:00",
                pid=os.getpid(),
            ),
        )

    assert manager.list_idle_recurring_chat_ids() == [idle]


def test_a_recurring_chat_back_up_after_a_turn_was_cut_off_is_interrupted_not_idle(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its agent is up and idle again, but the chat list reads it ``interrupted`` until a message reaches it, and the
    idle recurring chats are the ones the chat list reports as idle."""
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    chat_id = ChatId(f"agent-{uuid4().hex}")
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={RecurringChatKey("routine:r0"): _keyed_entry(chat_id)})
    )
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats", recurring_chats_store=pointer_store)
    try:
        state_dir = _turn_in_flight(manager, tmp_path, chat_id)
        _set_lifecycle(manager, "DONE", chat_id)
        (state_dir / "active").unlink()
        _set_lifecycle(manager, "WAITING", chat_id)
        status = _shown_status(manager, chat_id)
        idle_recurring_chat_ids = manager.list_idle_recurring_chat_ids()
    finally:
        manager.stop()

    assert status is ChatStatus.INTERRUPTED
    assert idle_recurring_chat_ids == []


def test_a_keyed_chat_whose_first_call_is_still_starting_its_agent_is_not_an_idle_recurring_chat(
    broadcaster: WebSocketBroadcaster, tmp_path: Path
) -> None:
    """The kill order's first place is for a recurring chat between recurrences. While its key's first call is in
    flight, the agent it creates reads idle (a dead reading of an agent never seen alive is no evidence), and a kill
    then would fail the call."""
    agent_id = MngrAgentId()
    chat_id = ChatId(str(agent_id))
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={_DIGEST_KEY: entry_of_first_call_in_flight(_digest_call(), chat_id)})
    )
    manager = AgentManager.build(broadcaster, chat_files_root=tmp_path / "chats", recurring_chats_store=pointer_store)
    try:
        _observe_lifecycle(manager, agent_id, AgentLifecycleState.STOPPED, datetime.now(timezone.utc))
        status = _shown_status(manager, chat_id)
        idle_recurring_chat_ids = manager.list_idle_recurring_chat_ids()
    finally:
        manager.stop()

    assert status is ChatStatus.IDLE
    assert idle_recurring_chat_ids == []


def test_the_manager_gives_its_prioritizer_the_idle_recurring_chats(broadcaster: WebSocketBroadcaster) -> None:
    """The prioritizer reads the idle recurring chats from the manager on each pass. Its pass reads pids from the
    workspace's registry and writes ``/proc``, so the wiring is pinned rather than run."""
    manager = AgentManager.build(broadcaster)
    try:
        assert manager._oom_prioritizer._list_idle_recurring_chat_ids == manager.list_idle_recurring_chat_ids
    finally:
        manager.stop()


def test_with_one_ended_recurrence_kept_the_third_recurrence_prunes_the_first_after_its_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    """With a finite K, pruning destroys, in one command and once the call is answered, the agents of every recurrence
    older than the K most recent ended ones; the record keeps their entries, and the transcript passes over them
    without logging it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, kept_recurrences=1)
    try:
        second = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_settled(chat.record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        mngr.hold("prune", "destroy ")
        third = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_logged(mngr, "destroy ")
        is_tracked_while_held = chat.manager.get_agent_by_id(chat.chat_id) is not None
        mngr.release("prune")
        wait_until_true(lambda: chat.manager.get_agent_by_id(chat.chat_id) is None, 5, "the pruned agent's removal")
        record = _wait_until_settled(chat.record_store, chat.chat_id)
        loguru_records.clear()
        segments = chat.manager.get_chat_segments(chat.chat_id)
    finally:
        chat.manager.stop()

    assert [line for line in mngr.lines() if line.startswith("destroy ")] == [f"destroy {chat.chat_id} --force"]
    assert is_tracked_while_held
    assert record.member_agent_ids == (chat.chat_id, second.answer.agent_id, third.answer.agent_id)
    assert segments is not None
    assert [segment.agent.id for segment in segments] == [second.answer.agent_id, third.answer.agent_id]
    assert not any(chat.chat_id in line for line in loguru_records)


def test_with_every_recurrence_kept_no_recurrence_is_pruned(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat app's K, as released, keeps every recurrence, as an archived agent."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        for _ in range(3):
            _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
            _wait_until_settled(chat.record_store, chat.chat_id)
            _wait_until_no_call_holds_the_key(chat.manager)
        is_first_tracked = chat.manager.get_agent_by_id(chat.chat_id) is not None
    finally:
        chat.manager.stop()

    assert not any(line.startswith("destroy ") for line in mngr.lines())
    assert is_first_tracked


def test_a_prune_whose_destroy_fails_is_logged_and_fails_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    """A failure in pruning is logged and fails nothing; the agent mngr would not destroy stays listed, and the key's
    next call starts its recurrence."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, kept_recurrences=0)
    mngr.refuse("prune", "destroy ")
    try:
        second = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_logged(mngr, "destroy ")
        wait_until_true(
            lambda: any(line.startswith("WARNING") and chat.chat_id in line for line in loguru_records),
            5,
            "the failed prune's warning",
        )
        is_first_tracked = chat.manager.get_agent_by_id(chat.chat_id) is not None
        _wait_until_settled(chat.record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        third = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        chat.manager.stop()

    assert is_first_tracked
    assert (second.answer.recurrence, third.answer.recurrence) == (2, 3)


def test_a_message_held_during_a_recurrence_that_carries_a_report_beside_a_persons_words_reaches_the_next_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a held send that is wholly a task's report is the previous recurrence's; one that carries a person's words
    beside a report, as a queue flushed into one message does, is the person's, and the commit delivers it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(
            chat.chat_id, "m-mixed", f"Also check the calendar\n{_HELD_REPORT_TEXT}", HeldSendOrigin.CLIENT
        )
        mngr.release("create")
        started = _started(answer.result(timeout=30))
        _wait_until_settled(chat.record_store, chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()

    held_deliveries = [line for line in mngr.lines() if line.startswith("deliver ") and "recurrence-" not in line]
    assert held_deliveries == [f"deliver {started.answer.agent_id} m-mixed"]


def test_when_mngr_cannot_be_started_after_a_commit_the_workers_step_is_logged_and_pruning_still_runs(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    """None of the work after the commit can fail the call, and a step that fails is logged and the next still runs;
    here mngr stops being runnable once the held sends are on their way, so the workers' stop cannot even be started,
    and pruning is still tried, and logged too."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, kept_recurrences=0)
    worker_id, _worker = _seed_worker(chat.manager, chat.chat_id)
    chat.sender.gated_message_ids.add("m-held")
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    binary = Path(mngr.binary)
    try:
        _wait_until_logged(mngr, "create ")
        chat.manager.hold_send(chat.chat_id, "m-held", "Also check the calendar", HeldSendOrigin.CLIENT)
        mngr.release("create")
        _started(answer.result(timeout=30))
        binary.chmod(0o644)
        chat.sender.gate.set()
        wait_until_true(
            lambda: any(line.startswith("WARNING") and "pruned" in line for line in loguru_records),
            5,
            "the prune's warning",
        )
    finally:
        binary.chmod(0o755)
        pool.shutdown()
        chat.manager.stop()

    warnings = [line for line in loguru_records if line.startswith("WARNING")]
    worker_warning = next(index for index, line in enumerate(warnings) if worker_id in line)
    prune_warning = next(index for index, line in enumerate(warnings) if "pruned" in line)
    assert worker_warning < prune_warning


_LEFT_REQUEST_ID: Final[str] = "run-2"
_LEFT_HANDOFF_ID: Final[str] = "5e771e0f2b3c4d5e"
_LEFT_STARTED_AT: Final[datetime] = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
# The turn a next agent writes for the opening message it took.
_OPENING_TURN: Final[dict[str, Any]] = {
    "event_id": "n-1",
    "type": "user_message",
    "content": _DIGEST_OPENING_MESSAGE,
    "timestamp": "2026-12-01T09:00:30+00:00",
}


class _CallLeftInFlight(FrozenModel):
    """A key's chat as a restart in the middle of its second call finds it, and the manager built over it."""

    model_config = {"arbitrary_types_allowed": True}

    manager: AgentManager
    pointer_store: InMemoryRecurringChatsStore
    record_store: InMemoryChatRecordStore
    chat_id: ChatId
    next_agent_id: str
    entry: RecurringChatEntry
    previous_entry: ChatAgentEntry
    call: RecurrenceCall
    sender: _LoggingSender
    listing: tuple[AgentInfo, ...]


def _call_left_in_flight(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    *,
    chat_id: ChatId | None = None,
    is_call_on_record: bool = True,
    is_next_agent_on_record: bool = False,
    previous_name: str = _DIGEST_CHAT_NAME,
    next_agent_events: list[dict[str, Any]] | None = None,
    held_sends: tuple[HeldSend, ...] = (),
    is_busy_replaced: bool = False,
    auto_open: AutoOpenReactor | None = None,
    is_first_listing_failed: bool = False,
    other_records: tuple[ChatRecord, ...] = (),
    other_agents: tuple[AgentInfo, ...] = (),
    is_secondary: bool = False,
    taken_up_at_recurrence: int | None = None,
    message_stamps: MessageStampStore | None = None,
    abandoned_requests: tuple[str, ...] = (),
    record_store: InMemoryChatRecordStore | None = None,
    is_previous_agent_listed: bool = True,
    is_previous_entry_closed: bool = False,
) -> _CallLeftInFlight:
    """A chat of one agent at recurrence 1, whose key's second call an earlier process of the chat app left in flight:
    written down in the pointer file, and in the record when ``is_call_on_record``, which lists the next agent after
    the previous one, closed, when ``is_next_agent_on_record``; the previous agent under ``previous_name``; and the
    next agent listed by mngr with ``next_agent_events`` as its transcript, unless they are None. The record's
    replacement holds ``held_sends``, and the call says whether it stopped a busy recurrence. The manager is built with
    mngr listing exactly these agents, or failing to list them when ``is_first_listing_failed``, raising windows
    through ``auto_open`` when it is given, and is not started. Other chats' records and agents are there beside them
    when given. The manager is a secondary chat app when ``is_secondary``. When ``taken_up_at_recurrence`` is given,
    the call took the chat up instead: a routine's chat whose agent carries that number, entered under the key on it,
    whose next agent is named after the chat's title. The manager stamps chats as messaged in ``message_stamps`` when
    it is given. The call wrote ``abandoned_requests`` down as pending when it stopped the previous agent. The records
    are kept in ``record_store`` when it is given, and mngr does not list the previous agent unless
    ``is_previous_agent_listed``. The record lists the previous agent as ended, and not the next one, when
    ``is_previous_entry_closed``: a commit closed its entry and could not append the next."""
    chat_id = chat_id if chat_id is not None else ChatId(f"agent-{uuid4().hex}")
    next_agent_id = f"agent-{uuid4().hex}"
    account_id = _signed_in_anthropic_account()
    call = _digest_call(request_id=_LEFT_REQUEST_ID)
    previous_entry = make_chat_agent_entry(1, chat_id, is_archived=False, account_id=account_id)
    handoff = replacement_handoff_record(
        handoff_id=_LEFT_HANDOFF_ID,
        request_id=_LEFT_REQUEST_ID,
        started_at=_LEFT_STARTED_AT,
        account=resolve_account(account_id),
        harness=HarnessType.CLAUDE,
        retiring=previous_entry,
        next_agent_id=next_agent_id,
        chat_name=_DIGEST_CHAT_NAME if taken_up_at_recurrence is None else canonical_agent_name(_ROUTINE_CHAT_TITLE),
        chat_title=_DIGEST_CHAT_TITLE if taken_up_at_recurrence is None else _ROUTINE_CHAT_TITLE,
        project_label="inbox",
    )
    record_store = record_store if record_store is not None else InMemoryChatRecordStore()
    for other_record in other_records:
        record_store.write(other_record)
    closed_previous_entry = previous_entry.model_copy_update(
        to_update(previous_entry.field_ref().ended_at, _LEFT_STARTED_AT),
        to_update(previous_entry.field_ref().archived_name, f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}"),
        to_update(previous_entry.field_ref().final_event_count, 1),
    )
    recorded_agents = (
        (
            closed_previous_entry,
            ChatAgentEntry(
                seq=2,
                agent_id=next_agent_id,
                lane="anthropic",
                account_id=account_id,
                harness=HarnessType.CLAUDE,
                started_at=_LEFT_STARTED_AT,
                is_fresh_start=True,
            ),
        )
        if is_next_agent_on_record
        else (closed_previous_entry if is_previous_entry_closed else previous_entry,)
    )
    if is_call_on_record or is_next_agent_on_record:
        record_store.write(
            ChatRecord(
                chat_id=chat_id,
                agents=recorded_agents,
                handoff=handoff.model_copy_update(to_update(handoff.field_ref().held_sends, held_sends))
                if is_call_on_record
                else None,
            )
        )
    entry = RecurringChatEntry(
        chat_id=chat_id,
        recurrence=1 if taken_up_at_recurrence is None else taken_up_at_recurrence,
        started_at=datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc),
        last_request=FinishedRecurrenceRequest(
            request_id=_DIGEST_FIRST_REQUEST_ID,
            answer=StartedRecurrenceAnswer(
                outcome=RecurrenceOutcome.STARTED,
                agent_id=chat_id,
                recurrence=1,
                is_chat_created=True,
                is_busy_replaced=False,
                opening_event_id=None,
            ),
        )
        if taken_up_at_recurrence is None
        else None,
        in_flight=RecurrenceCallInFlight(
            request_id=_LEFT_REQUEST_ID,
            handoff_id=_LEFT_HANDOFF_ID,
            next_agent_id=next_agent_id,
            recipe=call.recipe,
            opening_message=call.opening_message,
            is_busy_replaced=is_busy_replaced,
            abandoned_requests=abandoned_requests,
        ),
        abandoned_requests=(),
    )
    pointer_store = InMemoryRecurringChatsStore(recurring_chats=RecurringChatsFile(chats={_DIGEST_KEY: entry}))
    previous_labels = (
        {
            "display_name": _DIGEST_CHAT_TITLE,
            "routine": "morning-digest",
            "project": "inbox",
            "account": account_id,
            RECURRENCE_ID_LABEL_KEY: f"recurrence-{chat_id}",
            RECURRENCE_SEQ_LABEL_KEY: "1",
        }
        if taken_up_at_recurrence is None
        else {
            "display_name": _ROUTINE_CHAT_TITLE,
            "routine": _ROUTINE_ID,
            "workspace": "ws-1",
            "account": account_id,
            RECURRENCE_ID_LABEL_KEY: f"recurrence-agent-{uuid4().hex}",
            RECURRENCE_SEQ_LABEL_KEY: str(taken_up_at_recurrence),
        }
    )
    # An agent under its archival name was given the archival labels by the same rename.
    archival_labels = (
        {"archived_at": _LEFT_STARTED_AT.isoformat()} if previous_name == closed_previous_entry.archived_name else {}
    )
    listing = [
        *(
            (_listed_agent(tmp_path, chat_id, previous_name, {**previous_labels, **archival_labels}),)
            if is_previous_agent_listed
            else ()
        ),
        *other_agents,
    ]
    transcripts: dict[str, list[dict[str, Any]]] = {
        chat_id: [{"event_id": "e-1", "type": "user_message", "timestamp": "2026-11-30T09:00:00+00:00"}]
    }
    if next_agent_events is not None:
        next_labels = {
            "display_name": _DIGEST_CHAT_TITLE,
            "routine": "morning-digest",
            "project": "inbox",
            "account": account_id,
            "chat_id": chat_id,
            "chat_seq": "2",
            RECURRENCE_ID_LABEL_KEY: f"recurrence-{next_agent_id}",
            RECURRENCE_SEQ_LABEL_KEY: "2",
        }
        listing.append(_listed_agent(tmp_path, next_agent_id, handoff.chat_name, next_labels))
        transcripts[next_agent_id] = next_agent_events
    manager, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=pointer_store,
        chat_record_store=record_store,
        agent_lister=_failing_listing if is_first_listing_failed else lambda: listing,
        auto_open=auto_open,
        is_secondary=is_secondary,
        message_stamps=message_stamps,
    )
    sender = _LoggingSender(mngr=mngr)
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: sender.reader(agent_info, transcripts.get(agent_info.id, [])),
            drain_to_composer=lambda agent_info: "",
            deliver=sender.deliver,
        )
    )
    return _CallLeftInFlight(
        manager=manager,
        pointer_store=pointer_store,
        record_store=record_store,
        chat_id=chat_id,
        next_agent_id=next_agent_id,
        entry=entry,
        previous_entry=previous_entry,
        call=call,
        sender=sender,
        listing=tuple(listing),
    )


def _failing_listing() -> list[AgentInfo]:
    raise OSError("mngr did not answer")


def _listed_agent(tmp_path: Path, agent_id: str, name: str, labels: dict[str, str]) -> AgentInfo:
    return AgentInfo(
        id=agent_id,
        name=name,
        state="RUNNING",
        agent_state_dir=tmp_path / "agents" / agent_id,
        claude_config_dir=tmp_path / "claude" / agent_id,
        labels=labels,
    )


def _wait_until_the_keys_settle_lets_go(manager: AgentManager) -> None:
    """Wait until no settle holds the key: a call arriving before then is refused ``converging`` and runs no settle of
    its own."""
    with manager._lock:
        settle = manager._recurrence_settles_by_key.get(_DIGEST_KEY)
    if settle is not None:
        wait_until_true(settle.done.done, 10, "the key's settle to let go of it")


def _wait_until_no_call_in_flight(store: RecurringChatsStore) -> RecurringChatEntry | None:
    wait_until_true(
        lambda: (entry := store.read().chats.get(_DIGEST_KEY)) is None or entry.in_flight is None,
        8,
        "the call left in flight to be settled",
    )
    return store.read().chats.get(_DIGEST_KEY)


def _wait_until_the_record_carries_no_replacement(store: ChatRecordStore, chat_id: ChatId) -> ChatRecord:
    wait_until_true(
        lambda: (record := store.read(chat_id)) is not None and record.handoff is None,
        8,
        "the record to carry no replacement",
    )
    record = store.read(chat_id)
    assert record is not None
    return record


def test_a_restart_that_finds_a_call_only_the_file_names_clears_it_with_no_mngr_command_and_keeps_no_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call was cut short before it was written into the record, so nothing was done. It is cleared, and an undo
    the restart caused stores no answer, so a repeat of the request starts the recurrence."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, is_call_on_record=False)
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        mngr_lines_of_the_settle = mngr.lines()
        answer_to_the_repeat = _started(left.manager.new_recurrence(_DIGEST_KEY, left.call))
    finally:
        left.manager.stop()

    assert mngr_lines_of_the_settle == []
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))
    assert answer_to_the_repeat.answer.recurrence == 2


def _held_send(message_id: str) -> HeldSend:
    return HeldSend(
        message_id=message_id, text="Are you there?", origin=HeldSendOrigin.CLIENT, received_at=_LEFT_STARTED_AT
    )


def test_a_restart_that_finds_no_next_agent_clears_the_record_then_the_file_and_hands_the_held_sends_back(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call is undone. Its next agent, which mngr does not list, is destroyed by its id all the same, since a
    create may have made it. The chat keeps its record, of its one agent, with no replacement in progress, and what the
    call held goes to the agent the chat stays on."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, held_sends=(_held_send("m-held"),))
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        _wait_until_logged(mngr, "deliver ")
    finally:
        left.manager.stop()

    assert left.record_store.read(left.chat_id) == ChatRecord(chat_id=left.chat_id, agents=(left.previous_entry,))
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))
    assert mngr.lines() == [f"destroy {left.next_agent_id} --force", f"deliver {left.chat_id} m-held"]


def test_a_restart_that_finds_the_previous_agent_under_its_temporary_name_renames_it_back_then_clears_the_call(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The previous agent was renamed aside, and gets back the name it had, which the record's replacement names, once
    the next agent is destroyed by its id; then the call is cleared."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, previous_name=swap_name(_LEFT_HANDOFF_ID))
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        previous_name = left.manager.get_agent_by_id(left.chat_id)
    finally:
        left.manager.stop()

    assert mngr.lines() == [f"destroy {left.next_agent_id} --force", f"rename {left.chat_id} {_DIGEST_CHAT_NAME}"]
    assert previous_name is not None and previous_name.name == _DIGEST_CHAT_NAME
    assert left.record_store.read(left.chat_id) == ChatRecord(chat_id=left.chat_id, agents=(left.previous_entry,))
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))


def test_a_restart_that_finds_a_next_agent_whose_transcript_holds_no_turn_destroys_it_before_renaming_back(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next agent holds nothing, and holds the chat's name, which the rename back needs; it is destroyed first, and
    the chat app no longer tracks it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[{"event_id": "n-0", "type": "assistant_message"}],
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        next_agent = left.manager.get_agent_by_id(left.next_agent_id)
    finally:
        left.manager.stop()

    assert mngr.lines() == [
        f"destroy {left.next_agent_id} --force",
        f"rename {left.chat_id} {_DIGEST_CHAT_NAME}",
    ]
    assert next_agent is None
    assert left.record_store.read(left.chat_id) == ChatRecord(chat_id=left.chat_id, agents=(left.previous_entry,))
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))


def test_a_restart_counts_the_model_and_effort_commands_the_chat_app_sent_first_as_no_turn_and_undoes_the_call(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test is the one a handoff uses for a genuine user turn, so the commands that put the next agent on the
    chat's model before its opening message do not count."""
    mngr = write_scripted_mngr_binary(tmp_path)
    model_commands = [
        {"event_id": "n-0", "type": "user_message", "display": "hidden", "timestamp": "2026-12-01T09:00:10+00:00"},
        {"event_id": "n-1", "type": "user_message", "display": "hidden", "timestamp": "2026-12-01T09:00:11+00:00"},
    ]
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=model_commands,
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert mngr.lines() == [
        f"destroy {left.next_agent_id} --force",
        f"rename {left.chat_id} {_DIGEST_CHAT_NAME}",
    ]
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))


# What a next agent's transcript may hold once its opening message was delivered.
_NEXT_AGENT_TRANSCRIPTS: Final[dict[str, list[dict[str, Any]]]] = {
    "nothing": [],
    "the model command": [{**genuine_user_turn("/model opus", "n-0"), "display": "hidden"}],
    "a turn saying something else": [genuine_user_turn("Write yesterday's digest", "n-1")],
    "a turn carrying the opening message": [genuine_user_turn(_DIGEST_OPENING_MESSAGE, "n-1")],
}


@pytest.mark.parametrize("transcript", sorted(_NEXT_AGENT_TRANSCRIPTS))
def test_a_restart_and_a_running_call_agree_on_whether_a_next_agent_took_its_opening_message(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transcript: str
) -> None:
    """One test decides whether the next agent accepted the opening message, for the call that waits on it and for the
    settle of a call a restart cut short, so a transcript starts a recurrence in one exactly when it does in the
    other."""
    events = _NEXT_AGENT_TRANSCRIPTS[transcript]
    running_dir, restarted_dir = tmp_path / "running", tmp_path / "restarted"
    running_dir.mkdir()
    restarted_dir.mkdir()
    chat = _recurring_chat(
        broadcaster,
        running_dir,
        monkeypatch,
        write_scripted_mngr_binary(running_dir),
        opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS,
    )
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = events
    try:
        answer = chat.manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        chat.manager.stop()
    left = _call_left_in_flight(
        broadcaster,
        restarted_dir,
        monkeypatch,
        write_scripted_mngr_binary(restarted_dir),
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=events,
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert settled is not None
    is_started_while_running = isinstance(answer, RecurrenceStarted)
    assert is_started_while_running is (transcript == "a turn carrying the opening message")
    assert (settled.recurrence == 2) is is_started_while_running


def test_a_commit_a_restart_finishes_begins_the_recurrence_at_the_turn_the_next_agent_took_the_opening_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recurrence began when the next agent took the opening message, before the restart, so the record's start of
    the next agent, which the divider shows, and the key's ``started_at`` are the time of that turn and not the time of
    the restart."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[{**_OPENING_TURN, "timestamp": _OPENING_TAKEN_AT.isoformat()}],
    )
    try:
        left.manager.start_without_observe()
        record = _wait_until_the_record_carries_no_replacement(left.record_store, left.chat_id)
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert (record.agents[-1].agent_id, record.agents[-1].started_at) == (left.next_agent_id, _OPENING_TAKEN_AT)
    assert settled is not None and settled.started_at == _OPENING_TAKEN_AT


def test_a_commit_a_restart_finishes_dates_an_opening_turn_with_no_time_by_the_settles_read_of_the_transcript(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For a turn carrying the opening message with no time the harness wrote, the recurrence begins when the settle
    read the next agent's transcript and found the turn: after the restart, and before the commit archives the previous
    agent."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[{key: value for key, value in _OPENING_TURN.items() if key != "timestamp"}],
    )
    archival = f"rename {left.chat_id} archived-"
    mngr.hold("archive", archival)
    try:
        restarted_at = datetime.now(timezone.utc)
        left.manager.start_without_observe()
        _wait_until_logged(mngr, archival)
        archived_from = datetime.now(timezone.utc)
        mngr.release("archive")
        record = _wait_until_the_record_carries_no_replacement(left.record_store, left.chat_id)
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    begun_at = record.agents[-1].started_at
    assert restarted_at <= begun_at <= archived_from
    assert settled is not None and settled.started_at == begun_at


def test_a_restart_that_finds_a_next_agent_holding_a_turn_commits_the_call_and_a_repeat_of_it_gets_started(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opening message reached the next agent, so the recurrence has started. The previous agent is archived in the
    one command a commit archives it with, the record moves onto the next agent, and the key's entry is on the next
    recurrence with the call's answer kept, which says whether the call stopped a busy recurrence and opens on the
    switch."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[_OPENING_TURN],
        is_busy_replaced=True,
    )
    try:
        left.manager.start_without_observe()
        record = _wait_until_the_record_carries_no_replacement(left.record_store, left.chat_id)
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        answer_to_the_repeat = _started(left.manager.new_recurrence(_DIGEST_KEY, left.call))
    finally:
        left.manager.stop()

    (archive,) = mngr.lines()
    assert archive.startswith(f"rename {left.chat_id} archived-1-{_DIGEST_CHAT_NAME}-{left.chat_id} ")
    for label in (f"display_name={_DIGEST_CHAT_TITLE} (archived 1)", f"chat_id={left.chat_id}", "chat_seq=1"):
        assert f"--label {label}" in archive
    assert "--label archived_at=" in archive
    previous, following = record.agents
    assert previous.archived_name == f"archived-1-{_DIGEST_CHAT_NAME}-{left.chat_id}"
    assert previous.ended_at is not None and previous.final_event_count == 1
    assert (following.agent_id, following.seq, following.is_fresh_start) == (left.next_agent_id, 2, True)
    started = StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=left.next_agent_id,
        recurrence=2,
        is_chat_created=False,
        is_busy_replaced=True,
        opening_event_id=f"{left.chat_id}:switch:1",
        name=_DIGEST_CHAT_NAME,
        display_name=_DIGEST_CHAT_TITLE,
    )
    assert settled is not None and settled.started_at is not None
    assert settled == RecurringChatEntry(
        chat_id=left.chat_id,
        recurrence=2,
        started_at=settled.started_at,
        last_request=FinishedRecurrenceRequest(request_id=_LEFT_REQUEST_ID, answer=started),
        in_flight=None,
        abandoned_requests=(),
    )
    assert answer_to_the_repeat.answer == started


def test_a_restart_that_finds_the_previous_agent_under_its_archival_name_finishes_the_commit_whatever_the_next_holds(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archival is the commit's first step, so the commit had begun, and is finished, though the next agent's
    transcript holds nothing; the archival is not made again."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=[],
    )
    try:
        left.manager.start_without_observe()
        record = _wait_until_the_record_carries_no_replacement(left.record_store, left.chat_id)
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert mngr.lines() == []
    assert [agent.agent_id for agent in record.agents] == [left.chat_id, left.next_agent_id]
    assert settled is not None and settled.recurrence == 2 and settled.last_request is not None
    assert settled.last_request.request_id == _LEFT_REQUEST_ID


def test_a_restart_that_finds_the_next_agent_on_the_record_writes_only_the_files_part_of_the_commit(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit was cut short between the record and the pointer file. The record is left as it is, no mngr command
    runs, and the key's entry moves on to the next recurrence."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        is_next_agent_on_record=True,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=[_OPENING_TURN],
    )
    recorded_agents = left.record_store.read(left.chat_id)
    try:
        left.manager.start_without_observe()
        record = _wait_until_the_record_carries_no_replacement(left.record_store, left.chat_id)
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert mngr.lines() == []
    assert recorded_agents is not None and record.agents == recorded_agents.agents
    assert settled is not None and settled.recurrence == 2 and settled.in_flight is None
    assert settled.last_request is not None and settled.last_request.request_id == _LEFT_REQUEST_ID


def test_a_commit_a_restart_finds_on_the_record_gives_the_key_the_records_start_of_the_next_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record, whose start of the next agent the divider shows, was written before the restart; the key's
    ``started_at`` is that time too, and not the time of the restart."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        is_next_agent_on_record=True,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=[_OPENING_TURN],
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert settled is not None and (settled.recurrence, settled.started_at) == (2, _LEFT_STARTED_AT)


@pytest.mark.parametrize("settlement", ["commit", "undo"])
def test_a_commit_made_at_start_asks_for_the_chats_window_once_and_an_undo_asks_for_nothing(
    settlement: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asking for the window is a step of the recurrence's commit, wherever the commit runs; an undo starts no
    recurrence."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, shell = _reactor_over_one_client()
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        next_agent_events=[_OPENING_TURN] if settlement == "commit" else None,
        auto_open=reactor,
    )
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
        if settlement == "commit":
            _flush_once_owed(reactor, left.chat_id)
    finally:
        left.manager.stop()
    reactor.flush()
    reactor.flush()

    expected = [(chat_root_path(left.chat_id), "c1")] if settlement == "commit" else []
    assert _windows_shown(shell) == expected


def test_a_commit_made_at_start_delivers_the_held_sends_to_the_next_agent_and_is_never_resumed_as_a_handoff(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    """The settle delivers what the call held, itself, and only then clears the replacement off the record; the resume
    of handoffs at start, which runs while it does, leaves the replacement alone, though the pointer file no longer
    names it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[_OPENING_TURN],
        held_sends=(_held_send("m-held"),),
    )
    left.sender.gated_message_ids.add("m-held")
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
        left.manager._resume_handoffs()
        left.sender.gate.set()
        record = _wait_until_the_record_carries_no_replacement(left.record_store, left.chat_id)
    finally:
        left.sender.gate.set()
        left.manager.stop()

    assert not any(line.startswith("INFO Resuming the switch of chat") for line in loguru_records)
    archive, delivery = mngr.lines()
    assert archive.startswith(f"rename {left.chat_id} archived-1-")
    assert delivery == f"deliver {left.next_agent_id} m-held"
    assert [agent.agent_id for agent in record.agents] == [left.chat_id, left.next_agent_id]


def _secret_answer(request_id: str) -> str:
    """The chat app's notice that the user stored the secret a request asked for."""
    return format_secret_resolution_notice(
        SecretResolutionVerdict.STORED, request_id, "data/.secrets/svc.env", ("SVC_TOKEN",), None
    )


def test_a_commit_made_at_start_notes_what_was_pending_at_the_stop_and_a_request_the_next_agent_filed_is_answered(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a commit abandons is decided when the previous agent is stopped, and the call in flight keeps it. A commit
    made after a restart notes that set and nothing pending at the settle, so the secret request the next agent filed
    before the restart is not abandoned, and its answer is not dropped."""
    mngr = write_scripted_mngr_binary(tmp_path)
    permission_at_the_stop, secret_at_the_stop = f"perm-{uuid4().hex}", f"secret-{uuid4().hex}"
    secret_of_the_next_agent = f"secret-{uuid4().hex}"
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        next_agent_events=[_OPENING_TURN],
        abandoned_requests=(permission_at_the_stop, secret_at_the_stop),
    )
    with left.manager._lock:
        left.manager._pending_permission_ids_by_agent[left.chat_id] = {permission_at_the_stop}
    left.manager.set_pending_secret_request_ids_reader(
        lambda chat_id: (secret_at_the_stop, secret_of_the_next_agent) if chat_id == left.chat_id else ()
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        is_answer_to_the_next_agent_dropped = left.manager.drop_late_answer(
            left.chat_id, _secret_answer(secret_of_the_next_agent)
        )
    finally:
        left.manager.stop()

    assert settled is not None
    assert settled.abandoned_requests == (permission_at_the_stop, secret_at_the_stop)
    assert not is_answer_to_the_next_agent_dropped


class _FirstCallLeftInFlight(FrozenModel):
    """A key whose first call an earlier process of the chat app left in flight, and the manager built over it."""

    model_config = {"arbitrary_types_allowed": True}

    manager: AgentManager
    pointer_store: InMemoryRecurringChatsStore
    chat_id: ChatId
    chat_folder: Path
    call: RecurrenceCall


def _first_call_left_in_flight(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    *,
    agent_events: list[dict[str, Any]] | None,
    auto_open: AutoOpenReactor | None = None,
    message_stamps: MessageStampStore | None = None,
) -> _FirstCallLeftInFlight:
    """A key's entry with its first call in flight, the chat's folder the create wrote its settings into, and the
    chat's first agent listed by mngr with ``agent_events`` as its transcript, unless they are None. The manager is
    built with mngr listing exactly that agent, raising windows through ``auto_open`` and stamping chats as messaged
    in ``message_stamps`` when each is given, and is not started."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    call = _digest_call(request_id=_LEFT_REQUEST_ID)
    pointer_store = InMemoryRecurringChatsStore(
        recurring_chats=RecurringChatsFile(chats={_DIGEST_KEY: entry_of_first_call_in_flight(call, chat_id)})
    )
    chat_folder = tmp_path / "chats" / chat_id
    chat_folder.mkdir(parents=True)
    (chat_folder / "fast_mode.json").write_text("{}")
    labels = {
        "display_name": _DIGEST_CHAT_TITLE,
        "routine": "morning-digest",
        "account": _signed_in_anthropic_account(),
        RECURRENCE_ID_LABEL_KEY: f"recurrence-{chat_id}",
        RECURRENCE_SEQ_LABEL_KEY: "1",
    }
    listing = [] if agent_events is None else [_listed_agent(tmp_path, chat_id, _DIGEST_CHAT_NAME, labels)]
    manager, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=pointer_store,
        chat_record_store=FileChatRecordStore(root=tmp_path / "chats"),
        agent_lister=lambda: listing,
        auto_open=auto_open,
        message_stamps=message_stamps,
    )
    sender = _LoggingSender(mngr=mngr)
    manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: EventsReader(agent_events or []),
            drain_to_composer=lambda agent_info: "",
            deliver=sender.deliver,
        )
    )
    return _FirstCallLeftInFlight(
        manager=manager, pointer_store=pointer_store, chat_id=chat_id, chat_folder=chat_folder, call=call
    )


def test_a_restart_that_finds_a_keys_first_call_made_no_agent_removes_its_entry_and_the_chats_folder(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No chat was made, so the key has no entry again, and the folder the create wrote the chat's settings into goes
    too."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _first_call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, agent_events=None)
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert settled is None
    assert not left.chat_folder.exists()


def test_a_restart_that_finds_a_keys_first_agent_holding_no_turn_destroys_it_and_removes_the_entry(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent never took its opening message, so it holds nothing; it is destroyed, the chat app no longer tracks
    it, and the key has no entry again."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _first_call_left_in_flight(
        broadcaster, tmp_path, monkeypatch, mngr, agent_events=[{"event_id": "n-0", "type": "assistant_message"}]
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        agent = left.manager.get_agent_by_id(left.chat_id)
    finally:
        left.manager.stop()

    assert mngr.lines() == [f"destroy {left.chat_id} --force"]
    assert settled is None and agent is None
    assert not left.chat_folder.exists()


def test_a_keys_first_recurrence_a_restart_starts_begins_at_the_turn_its_agent_took_the_opening_message_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recurrence 1 began when the chat's agent took the opening message, before the restart, so the key's
    ``started_at`` is the time of that turn and not the time of the restart."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _first_call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        agent_events=[{**_OPENING_TURN, "timestamp": _OPENING_TAKEN_AT.isoformat()}],
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert settled is not None and (settled.recurrence, settled.started_at) == (1, _OPENING_TAKEN_AT)


def test_the_record_a_keys_second_call_writes_after_a_restart_started_recurrence_1_begins_it_at_the_opening_turn(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The restart started recurrence 1 at the turn the chat's agent took the opening message in, so the record the
    key's next call writes begins the chat's first agent there too."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _first_call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        agent_events=[{**_OPENING_TURN, "timestamp": _OPENING_TAKEN_AT.isoformat()}],
    )
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
        _started(left.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = _wait_until_settled(FileChatRecordStore(root=tmp_path / "chats"), left.chat_id)
    finally:
        left.manager.stop()

    assert (record.agents[0].agent_id, record.agents[0].started_at) == (left.chat_id, _OPENING_TAKEN_AT)


def test_a_restart_that_finds_a_keys_first_agent_holding_its_opening_message_starts_recurrence_1_and_asks_its_window(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent that has taken its opening message becomes recurrence 1, with ``started`` kept for a repeat of the
    request, and the commit asks for the chat's window."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, shell = _reactor_over_one_client()
    left = _first_call_left_in_flight(
        broadcaster, tmp_path, monkeypatch, mngr, agent_events=[_OPENING_TURN], auto_open=reactor
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        _flush_once_owed(reactor, left.chat_id)
        answer_to_the_repeat = _started(left.manager.new_recurrence(_DIGEST_KEY, left.call))
    finally:
        left.manager.stop()

    started = StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=left.chat_id,
        recurrence=1,
        is_chat_created=True,
        is_busy_replaced=False,
        opening_event_id=None,
        name=_DIGEST_CHAT_NAME,
        display_name=_DIGEST_CHAT_TITLE,
    )
    assert settled is not None and settled.started_at is not None
    assert settled == RecurringChatEntry(
        chat_id=left.chat_id,
        recurrence=1,
        started_at=settled.started_at,
        last_request=FinishedRecurrenceRequest(request_id=_LEFT_REQUEST_ID, answer=started),
        in_flight=None,
        abandoned_requests=(),
    )
    assert answer_to_the_repeat.answer == started
    assert mngr.lines() == []
    assert _windows_shown(shell) == [(chat_root_path(left.chat_id), "c1")]
    assert left.chat_folder.exists()


def _restarted_over(
    chat: _RecurringChat,
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    previous_name: str,
    next_agent_events: list[dict[str, Any]] | None = None,
) -> AgentManager:
    """A new manager over the chat's pointer file and records, as the chat app's next start builds it, with mngr
    listing the chat's previous agent, under ``previous_name``, and, when ``next_agent_events`` is given, the next
    agent of the call the pointer file has in flight, under the chat's name, with those events as its transcript;
    not started."""
    previous = chat.manager.get_agent_by_id(chat.chat_id)
    assert previous is not None
    listing = [_listed_agent(tmp_path, chat.chat_id, previous_name, dict(previous.labels))]
    in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    if next_agent_events is not None:
        assert in_flight is not None
        next_labels = {**previous.labels, "chat_id": chat.chat_id, "chat_seq": "2"}
        listing.append(_listed_agent(tmp_path, in_flight.next_agent_id, _DIGEST_CHAT_NAME, next_labels))
    restarted, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=chat.pointer_store,
        chat_record_store=chat.record_store,
        agent_lister=lambda: listing,
    )
    if next_agent_events is not None:
        assert in_flight is not None
        transcripts = {in_flight.next_agent_id: next_agent_events}
        restarted.set_handoff_capabilities(
            HandoffCapabilities(
                ensure_watcher=lambda agent_info: chat.sender.reader(agent_info, transcripts.get(agent_info.id, [])),
                drain_to_composer=lambda agent_info: "",
                deliver=chat.sender.deliver,
            )
        )
    return restarted


def test_a_failed_call_whose_undo_was_stuck_keeps_its_failure_across_a_restart_and_a_repeat_gets_it_and_starts_nothing(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only an undo the chat app's own stop or restart caused stores no answer. A call answered ``failed`` whose undo
    was left stuck keeps that failure through a restart: the settle at the next start finishes the undo and stores it,
    so a repeat of the request gets the same ``failed`` and starts nothing."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    model_state = get_model_state_path(HarnessType.CLAUDE, chat.manager._get_agent_state_dir(chat.chat_id))
    model_state.parent.mkdir(parents=True, exist_ok=True)
    model_state.write_text(json.dumps({"model": "no-such-model", "effort": "high", "fast": False}))
    rename_back = f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    mngr.refuse("rename-back", rename_back)
    call = _digest_call()
    try:
        failed = _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    finally:
        chat.manager.stop()
    assert in_flight is not None
    model_state.unlink()
    mngr.stop_refusing("rename-back")
    restarted = _restarted_over(chat, broadcaster, tmp_path, monkeypatch, mngr, swap_name(in_flight.handoff_id or ""))
    try:
        restarted.start_without_observe()
        settled = _wait_until_no_call_in_flight(chat.pointer_store)
        lines_before_the_repeat = mngr.lines()
        answer_to_the_repeat = restarted.new_recurrence(_DIGEST_KEY, call)
        lines_of_the_repeat = mngr.lines()[len(lines_before_the_repeat) :]
    finally:
        restarted.stop()

    assert failed.answer.detail.startswith("The chat's next agent refused the model no-such-model")
    assert lines_before_the_repeat[-1] == rename_back
    assert settled is not None and settled.last_request == FinishedRecurrenceRequest(
        request_id=call.request_id, answer=failed.answer
    )
    assert answer_to_the_repeat == failed
    assert lines_of_the_repeat == []


def test_a_failed_call_whose_stuck_undo_left_its_next_agent_is_undone_at_start_though_that_agent_took_the_opening(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call answered ``failed`` stays failed. Its next agent did not take the opening message in time, and the undo
    could not destroy it; the agent took the message later. The settle at the next start undoes the call all the same:
    it destroys the next agent, renames the previous one back, stores the failure, and commits nothing, so a repeat of
    the request gets the same ``failed`` and starts nothing."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, opening_acceptance_seconds=_SHORT_OPENING_ACCEPTANCE_SECONDS
    )
    call = _digest_call()
    chat.sender.written_instead[f"recurrence-{call.request_id}"] = []
    mngr.refuse("destroy", "destroy ")
    try:
        failed = _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    finally:
        chat.manager.stop()
    assert in_flight is not None and in_flight.handoff_id is not None
    mngr.stop_refusing("destroy")
    restarted = _restarted_over(
        chat,
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        swap_name(in_flight.handoff_id),
        next_agent_events=[_OPENING_TURN],
    )
    lines_before_the_restart = mngr.lines()
    try:
        restarted.start_without_observe()
        settled = _wait_until_no_call_in_flight(chat.pointer_store)
        lines_of_the_settle = mngr.lines()[len(lines_before_the_restart) :]
        previous = restarted.get_agent_by_id(chat.chat_id)
        is_next_tracked = restarted.get_agent_by_id(in_flight.next_agent_id) is not None
        answer_to_the_repeat = restarted.new_recurrence(_DIGEST_KEY, call)
        lines_of_the_repeat = mngr.lines()[len(lines_before_the_restart) + len(lines_of_the_settle) :]
    finally:
        restarted.stop()

    assert failed.answer.detail.startswith("The chat's next agent did not accept the opening message: ")
    assert lines_of_the_settle == [
        f"destroy {in_flight.next_agent_id} --force",
        f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}",
    ]
    assert previous is not None and previous.name == _DIGEST_CHAT_NAME and not is_next_tracked
    record = chat.record_store.read(chat.chat_id)
    assert record is not None and record.handoff is None and record.member_agent_ids == (chat.chat_id,)
    assert settled is not None and settled.recurrence == 1
    assert settled.last_request == FinishedRecurrenceRequest(request_id=call.request_id, answer=failed.answer)
    assert answer_to_the_repeat == failed
    assert lines_of_the_repeat == []


def test_a_failed_call_whose_undo_stuck_after_clearing_the_record_keeps_its_failure_when_a_restart_clears_the_call(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The undo renamed the previous agent back and cleared the record, and then could not clear the pointer file,
    which took the call's failure on the next write. The restart finds a call only the file names, clears it, and
    stores that failure, so a repeat of the request gets it and starts nothing."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("cause", "create ")
    mngr.hold("create", "create ")
    call = _digest_call()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        chat.pointer_store.refused_writes = 1
        mngr.release("create")
        failed = _failed(answer.result(timeout=30))
        record_while_stuck = chat.record_store.read(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()
    mngr.stop_refusing("cause")
    restarted = _restarted_over(chat, broadcaster, tmp_path, monkeypatch, mngr, _DIGEST_CHAT_NAME)
    try:
        restarted.start_without_observe()
        settled = _wait_until_no_call_in_flight(chat.pointer_store)
        lines_before_the_repeat = mngr.lines()
        answer_to_the_repeat = restarted.new_recurrence(_DIGEST_KEY, call)
        lines_of_the_repeat = mngr.lines()[len(lines_before_the_repeat) :]
    finally:
        restarted.stop()

    assert failed.answer.detail.startswith("The chat's next agent could not be created: ")
    assert record_while_stuck is not None and record_while_stuck.handoff is None
    assert settled is not None and settled.last_request == FinishedRecurrenceRequest(
        request_id=call.request_id, answer=failed.answer
    )
    assert answer_to_the_repeat == failed
    assert lines_of_the_repeat == []


def test_an_undo_at_start_that_cannot_rename_back_is_run_again_by_the_keys_next_call_which_goes_ahead_once_it_succeeds(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call stays in flight and the chat converging. A call that arrives for the key once the start's settle has
    let go of it runs the undo again: refused ``converging`` while the undo still fails, and taken in once it
    succeeds."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, previous_name=swap_name(_LEFT_HANDOFF_ID))
    rename_back = f"rename {left.chat_id} {_DIGEST_CHAT_NAME}"
    mngr.refuse("rename-back", rename_back)
    try:
        left.manager.start_without_observe()
        _wait_until_the_keys_settle_lets_go(left.manager)
        refusal = _refused(left.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        entry_while_stuck = left.pointer_store.read().chats[_DIGEST_KEY]
        mngr.stop_refusing("rename-back")
        answer = _started(left.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        left.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert entry_while_stuck.in_flight == left.entry.in_flight
    assert [line for line in mngr.lines() if line == rename_back] == [rename_back] * 3
    assert answer.answer.recurrence == 2


def test_a_call_left_in_flight_is_settled_only_once_mngrs_agents_are_read_which_the_observe_stream_may_do_first(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty listing would read every next agent as absent. While the first listing has failed nothing is settled,
    and a call for the key is refused ``converging`` with nothing undone; the observe stream's first full listing makes
    the agent list known, and the key is settled then."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        is_first_listing_failed=True,
    )
    try:
        left.manager.start_without_observe()
        refusal = _refused(left.manager.new_recurrence(_DIGEST_KEY, left.call))
        entry_before_the_listing = left.pointer_store.read().chats[_DIGEST_KEY]
        mngr_lines_before_the_listing = mngr.lines()
        left.manager._handle_observe_event(
            make_full_agent_state_event(
                [
                    _agent_details(agent.name, agent_id=MngrAgentId(agent.id), labels=agent.labels)
                    for agent in left.listing
                ]
            )
        )
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert entry_before_the_listing == left.entry and mngr_lines_before_the_listing == []
    assert mngr.lines() == [f"destroy {left.next_agent_id} --force", f"rename {left.chat_id} {_DIGEST_CHAT_NAME}"]
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))


# The first call's thread ends on the error by design, which pytest would otherwise report as unhandled.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_call_whose_thread_died_is_settled_by_the_keys_next_call_which_is_then_taken_in(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call of this process whose thread died, here on an error its own undo raised, left its entry in flight, which
    no call of this process runs any more. The key's next call settles it first, here by undoing it, and is then taken
    in as usual."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.manager.note_agent_list_known()
    mngr_binary = Path(mngr.binary)
    mngr.refuse("cause", "create ")
    mngr.hold("create", "create ")
    pool, dying = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        mngr_binary.chmod(0o644)
        mngr.release("create")
        with pytest.raises(ProcessSetupError):
            dying.result(timeout=30)
        entry_left_in_flight = chat.pointer_store.read().chats[_DIGEST_KEY]
        mngr_binary.chmod(0o755)
        mngr.stop_refusing("cause")
        answer = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record = _wait_until_the_record_carries_no_replacement(chat.record_store, chat.chat_id)
    finally:
        mngr_binary.chmod(0o755)
        chat.manager.stop()
        pool.shutdown()

    assert entry_left_in_flight.in_flight is not None
    assert answer.answer.recurrence == 2
    assert [agent.agent_id for agent in record.agents] == [chat.chat_id, answer.answer.agent_id]


@pytest.mark.parametrize("settlement", ["commit", "undo"])
def test_a_repeat_that_arrives_while_its_key_is_settled_waits_for_the_settle_and_is_then_taken_in(
    settlement: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repeat is not refused ``converging``, which would end the messaging script's wait. It waits for the settle,
    and gets the ``started`` a commit stored, or starts the recurrence when the settle undid the call, which stores no
    answer."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[_OPENING_TURN] if settlement == "commit" else None,
    )
    held_step = (
        f"rename {left.chat_id} archived-1-"
        if settlement == "commit"
        else f"rename {left.chat_id} {_DIGEST_CHAT_NAME}"
    )
    mngr.hold("settle", held_step)
    is_held = True
    answers: list[RecurrenceAnswer] = []
    repeat = threading.Thread(
        target=lambda: answers.append(left.manager.new_recurrence(_DIGEST_KEY, left.call)), daemon=True
    )
    try:
        left.manager.start_without_observe()
        _wait_until_logged(mngr, held_step)
        repeat.start()
        mngr.release("settle")
        is_held = False
        wait_until_true(lambda: bool(answers), 8, "the repeat's answer")
    finally:
        if is_held:
            mngr.release("settle")
        left.manager.stop()

    answer = _started(answers[0])
    assert answer.answer.recurrence == 2
    if settlement == "commit":
        assert answer.answer.agent_id == left.next_agent_id
    else:
        assert answer.answer.agent_id != left.next_agent_id


def test_a_repeat_that_waits_for_a_settle_is_answered_at_its_commit_while_the_settle_still_holds_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """None of the work after a commit delays its answer, a settle's commit included. The repeat gets ``started`` while
    the settle is still delivering the send the call held, and the settle lets go of the key only once it has delivered
    it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[_OPENING_TURN],
        held_sends=(_held_send("m-held"),),
    )
    left.sender.gated_message_ids.add("m-held")
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
        repeat = pool.submit(left.manager.new_recurrence, _DIGEST_KEY, left.call)
        wait_until_true(repeat.done, 4, "an answer to the repeat while the settle delivers the held send")
        with left.manager._lock:
            is_key_held_after_the_answer = _DIGEST_KEY in left.manager._recurrence_settles_by_key
        left.sender.gate.set()
        _wait_until_no_call_holds_the_key(left.manager)
    finally:
        left.sender.gate.set()
        pool.shutdown()
        left.manager.stop()

    answer = _started(repeat.result())
    assert answer.answer.agent_id == left.next_agent_id
    assert is_key_held_after_the_answer
    assert mngr.lines().count(f"deliver {left.next_agent_id} m-held") == 1


class _GatedAutoOpenReactor(AutoOpenReactor):
    """A reactor whose request for a chat's window waits for ``gate`` while ``is_gated`` is set."""

    is_gated: threading.Event = Field(default_factory=threading.Event)
    gate: threading.Event = Field(default_factory=threading.Event)

    def request_open_again(self, chat_id: ChatId) -> None:
        if self.is_gated.is_set():
            self.gate.wait(timeout=30)
        super().request_open_again(chat_id)


def test_a_repeat_that_settles_its_own_call_is_answered_at_the_settles_commit_while_the_settle_holds_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One owner at a time for each key, for a settle the repeat claims itself: the call's closing write failed, so its
    entry stays in flight once it lets go of the key; its repeat finds no settle running, settles the call, and gets
    ``started`` at that settle's commit, while the settle still asks for the window and holds the key."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor = _GatedAutoOpenReactor(ledger=AutoOpenLedger(path=None), shell=FakeShell())
    chat = _recurring_chat(
        broadcaster, tmp_path, monkeypatch, mngr, pointer_writes_left=_CALL_WRITES_BEFORE_ITS_CLOSE, auto_open=reactor
    )
    call = _digest_call()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        _wait_until_no_call_holds_the_key(chat.manager)
        chat.pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        reactor.is_gated.set()
        repeat = pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, call)
        wait_until_true(repeat.done, 4, "an answer to the repeat while its settle asks for the window")
        with chat.manager._lock:
            is_key_held_after_the_answer = _DIGEST_KEY in chat.manager._recurrence_settles_by_key
        reactor.gate.set()
        _wait_until_no_call_holds_the_key(chat.manager)
        entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    finally:
        reactor.gate.set()
        pool.shutdown()
        chat.manager.stop()

    assert _started(repeat.result()).answer == started.answer
    assert is_key_held_after_the_answer
    assert entry.in_flight is None and entry.recurrence == 2


def _profile_noting_a_wait(
    is_armed: threading.Event, is_waiting: threading.Event
) -> Callable[[FrameType, str, Any], None]:
    """A profile function for ``sys.setprofile`` that sets ``is_waiting`` once the thread it profiles starts to wait
    on a condition after ``is_armed`` is set: how a test learns that a call has stopped to wait, at a step no
    stand-in sees."""

    def profile(frame: FrameType, event: str, _arg: Any) -> None:
        if (
            event == "call"
            and is_armed.is_set()
            and frame.f_code.co_name == "wait"
            and frame.f_code.co_filename == threading.__file__
        ):
            is_waiting.set()

    return profile


def test_a_repeat_that_reaches_admission_while_another_repeat_settles_its_call_waits_for_the_settle_and_gets_its_answer(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeat of the call being settled waits for the settle and gets what it stored, also when the settle was
    claimed after the repeat had passed the check for one, here while the repeat waited on a fresh listing of mngr's
    agents because the chat app's view lagged mngr's. The settle answers no caller, so the repeat must not be joined to
    it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    is_listing_asked = threading.Event()
    is_listing_answered = threading.Event()
    listing: list[AgentInfo] = []

    def gated_listing() -> list[AgentInfo]:
        is_listing_asked.set()
        is_listing_answered.wait(timeout=30)
        return list(listing)

    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, agent_lister=gated_listing)
    agent_info = chat.manager.get_agent_info_by_id(chat.chat_id)
    assert agent_info is not None
    listing.append(agent_info)
    with chat.manager._lock:
        tracked = chat.manager._agents.pop(chat.chat_id)
    call = _digest_call()
    rename_back = f"rename {chat.chat_id} {_DIGEST_CHAT_NAME}"
    is_waiting = threading.Event()
    answers: list[RecurrenceAnswer] = []

    def repeat_whose_view_lags() -> None:
        sys.setprofile(_profile_noting_a_wait(is_listing_answered, is_waiting))
        try:
            answers.append(chat.manager.new_recurrence(_DIGEST_KEY, call))
        finally:
            sys.setprofile(None)

    lagging = threading.Thread(target=repeat_whose_view_lags, daemon=True)
    pool = ThreadPoolExecutor(max_workers=1)
    is_held = False
    try:
        lagging.start()
        wait_until_true(is_listing_asked.is_set, 4, "the lagging repeat's fresh listing")
        with chat.manager._lock:
            chat.manager._agents[chat.chat_id] = tracked
        mngr.refuse("create", "create ")
        mngr.refuse("back", rename_back)
        failed = _failed(chat.manager.new_recurrence(_DIGEST_KEY, call))
        mngr.stop_refusing("back")
        mngr.hold("settle", rename_back)
        is_held = True
        lines_before = len(mngr.lines())
        settling = pool.submit(chat.manager.new_recurrence, _DIGEST_KEY, call)
        wait_until_true(lambda: rename_back in mngr.lines()[lines_before:], 4, "the settle's rename back")
        is_listing_answered.set()
        wait_until_true(is_waiting.is_set, 4, "the lagging repeat's wait for an answer")
        mngr.release("settle")
        is_held = False
        answer_to_the_settling_repeat = settling.result(timeout=30)
        wait_until_true(lambda: bool(answers), 8, "an answer to the repeat admitted while the settle held its key")
    finally:
        is_listing_answered.set()
        if is_held:
            mngr.release("settle")
        pool.shutdown()
        chat.manager.stop()

    assert answer_to_the_settling_repeat == failed
    assert answers == [failed]


def test_a_users_handoff_left_in_flight_in_another_chat_is_resumed_at_the_start_that_settles_a_call(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The resume of handoffs, which runs while the call is being settled, leaves alone only the replacements of calls;
    a switch the user made in an ordinary chat is picked up where it was left."""
    mngr = write_scripted_mngr_binary(tmp_path)
    ordinary_id = f"agent-{uuid4().hex}"
    ordinary_record = ChatRecord(
        chat_id=ChatId(ordinary_id),
        agents=(make_chat_agent_entry(1, ordinary_id, is_archived=False),),
        handoff=make_chat_handoff_record(
            retiring_seq=1, next_agent_id=f"agent-{uuid4().hex}", phase=HandoffPhase.SWITCHING, handoff_id="h-user"
        ),
    )
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        other_records=(ordinary_record,),
        other_agents=(
            _listed_agent(tmp_path, ordinary_id, "Chat-1", {"display_name": "Chat 1", "account": "acct-1"}),
        ),
    )
    rename_back = f"rename {left.chat_id} {_DIGEST_CHAT_NAME}"
    mngr.hold("rename-back", rename_back)
    is_held = True
    try:
        left.manager.start_without_observe()
        _wait_until_logged(mngr, rename_back)
        left.manager._resume_handoffs()
        mngr.release("rename-back")
        is_held = False
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        wait_until_true(
            lambda: (record := left.record_store.read(ChatId(ordinary_id))) is not None
            and (record.handoff is None or record.handoff.phase is HandoffPhase.FAILED),
            8,
            "the user's switch to settle",
        )
    finally:
        if is_held:
            mngr.release("rename-back")
        left.manager.stop()

    assert any(line.startswith(f"rename {ordinary_id} archived-1-") for line in mngr.lines())
    assert [line for line in mngr.lines() if left.chat_id in line] == [rename_back]
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))


def test_a_secondary_chat_app_settles_no_call_left_in_flight(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview of the chat app leaves the work that acts on the workspace's agents to the live one, at start and when
    a call arrives, which it refuses ``unavailable``."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster, tmp_path, monkeypatch, mngr, previous_name=swap_name(_LEFT_HANDOFF_ID), is_secondary=True
    )
    try:
        left.manager.start_without_observe()
        refusal = _refused(left.manager.new_recurrence(_DIGEST_KEY, left.call))
    finally:
        left.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    assert mngr.lines() == []
    assert left.pointer_store.read().chats[_DIGEST_KEY] == left.entry


def test_a_taken_up_chats_first_replacement_cut_short_is_undone_at_start_and_its_key_stays_on_its_entered_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat taken up is entered under the key on the recurrence its agents carry, and when its replacement fails it
    stays under the key on that recurrence. Its agent, named after the routine, was not renamed aside; the next agent,
    created under the chat's title, is destroyed."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=_ROUTINE_ID,
        next_agent_events=[],
        taken_up_at_recurrence=4,
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert mngr.lines() == [f"destroy {left.next_agent_id} --force"]
    assert left.record_store.read(left.chat_id) == ChatRecord(chat_id=left.chat_id, agents=(left.previous_entry,))
    assert settled is not None and settled.recurrence == 4
    assert settled == left.entry.model_copy_update(to_update(left.entry.field_ref().in_flight, None))


def test_a_restart_that_finds_the_next_agent_on_a_record_already_cleared_of_the_call_writes_the_files_part(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A commit whose pointer file could not be written still delivers what the call held, and clears the replacement
    off the record. The record lists the next agent, so the commit is finished: the key's entry moves on, with the
    answer the call got, and the commit asks for the window."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, _shell = _reactor_over_one_client()
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        is_call_on_record=False,
        is_next_agent_on_record=True,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=[_OPENING_TURN],
        is_busy_replaced=True,
        auto_open=reactor,
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        _flush_once_owed(reactor, left.chat_id)
    finally:
        left.manager.stop()

    assert mngr.lines() == []
    assert settled is not None and settled.last_request is not None
    assert (settled.recurrence, settled.last_request.request_id) == (2, _LEFT_REQUEST_ID)
    assert settled.last_request.answer == StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=left.next_agent_id,
        recurrence=2,
        is_chat_created=False,
        is_busy_replaced=True,
        opening_event_id=f"{left.chat_id}:switch:1",
        name=_DIGEST_CHAT_NAME,
        display_name=_DIGEST_CHAT_TITLE,
    )


def test_a_restart_that_finds_on_the_record_a_next_agent_mngr_no_longer_lists_finishes_the_files_part_and_frees_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit stands as the record has it, though mngr no longer lists the next agent it moved the record onto. The
    key's entry moves on, keeping ``started`` for a repeat, which opens on the switch into that agent, since mngr still
    lists the previous agent before it; the commit asks for the window, touches no agent, and leaves the key free, so
    that its removal is not refused."""
    mngr = write_scripted_mngr_binary(tmp_path)
    reactor, _shell = _reactor_over_one_client()
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        is_call_on_record=False,
        is_next_agent_on_record=True,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=None,
        is_busy_replaced=True,
        auto_open=reactor,
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        _flush_once_owed(reactor, left.chat_id)
        removal = left.manager.remove_recurring_chat_key(_DIGEST_KEY)
    finally:
        left.manager.stop()

    assert mngr.lines() == []
    assert settled is not None and settled.last_request is not None
    assert (settled.recurrence, settled.started_at, settled.last_request.request_id) == (
        2,
        _LEFT_STARTED_AT,
        _LEFT_REQUEST_ID,
    )
    assert settled.last_request.answer == StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=left.next_agent_id,
        recurrence=2,
        is_chat_created=False,
        is_busy_replaced=True,
        opening_event_id=agent_switch_event_id(chat_id, 1),
    )
    assert removal is None and _DIGEST_KEY not in left.pointer_store.read().chats


def _chat_settled_onto_a_next_agent_mngr_no_longer_lists(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mngr: ScriptedMngr
) -> tuple[_CallLeftInFlight, ChatRecord | None]:
    """A key's chat as a settle at start leaves it: the key on recurrence 2, whose agent the record lists and mngr does
    not, while mngr lists the previous agent under its archival name. The manager is started; with it, the chat's
    record after the settle."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        is_call_on_record=False,
        is_next_agent_on_record=True,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=None,
    )
    left.manager.start_without_observe()
    settled = _wait_until_no_call_in_flight(left.pointer_store)
    assert settled is not None and settled.recurrence == 2
    _wait_until_no_call_holds_the_key(left.manager)
    return left, left.record_store.read(chat_id)


def _wait_until_no_call_holds_the_key(manager: AgentManager) -> None:
    """Wait until no call or settle holds the key. A call holds it until its work after the commit has returned, and a
    settle until it has written the pointer file and done that work: until then another call is refused
    ``converging``, and a GET leaves the key to the settle, and answers from the entry."""

    def is_key_free() -> bool:
        with manager._lock:
            return _DIGEST_KEY not in manager._recurrence_calls_by_key

    wait_until_true(is_key_free, 8, "every call and settle to let go of the key")


def test_a_call_after_a_restart_left_the_key_on_a_next_agent_mngr_no_longer_lists_finds_the_chat_gone(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settle leaves a chat whose active agent does not exist, which is gone for the key as any such chat is: the
    call drops the entry and creates a chat on recurrence 1, and the old chat is left as it is."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left, record_after_the_settle = _chat_settled_onto_a_next_agent_mngr_no_longer_lists(
        broadcaster, tmp_path, monkeypatch, mngr
    )
    try:
        answer = _started(left.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        entry = left.pointer_store.read().chats[_DIGEST_KEY]
        record = left.record_store.read(left.chat_id)
    finally:
        left.manager.stop()

    assert answer.chat_id != left.chat_id
    assert (answer.answer.recurrence, answer.answer.is_chat_created) == (1, True)
    assert (entry.chat_id, entry.recurrence) == (answer.chat_id, 1)
    assert record == record_after_the_settle
    assert [line.split()[0] for line in mngr.lines()] == ["create"]


def test_a_get_after_a_restart_left_the_key_on_a_next_agent_mngr_no_longer_lists_finds_the_chat_gone(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked for the key's chat after the settle, the chat app answers there is none, and drops the entry; the old chat
    is left as it is."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left, record_after_the_settle = _chat_settled_onto_a_next_agent_mngr_no_longer_lists(
        broadcaster, tmp_path, monkeypatch, mngr
    )
    try:
        current = left.manager.current_recurrence(_DIGEST_KEY)
        entries = left.pointer_store.read().chats
        record = left.record_store.read(left.chat_id)
    finally:
        left.manager.stop()

    assert current is None and entries == {}
    assert record == record_after_the_settle
    assert mngr.lines() == []


@pytest.mark.parametrize("call", ["replacement", "first call"])
def test_a_commit_finished_when_its_call_is_settled_stamps_the_chat_as_just_messaged(
    call: str, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opening message moves the chat up the list and counts for its recency rank. Only the commit
    stamps it, so a commit the settle finishes stamps it too."""
    mngr = write_scripted_mngr_binary(tmp_path)
    stamps = MessageStampStore(path=None)
    if call == "replacement":
        left: _CallLeftInFlight | _FirstCallLeftInFlight = _call_left_in_flight(
            broadcaster, tmp_path, monkeypatch, mngr, next_agent_events=[_OPENING_TURN], message_stamps=stamps
        )
    else:
        left = _first_call_left_in_flight(
            broadcaster, tmp_path, monkeypatch, mngr, agent_events=[_OPENING_TURN], message_stamps=stamps
        )
    started_at = time.time()
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    stamp = stamps.read().get(left.chat_id)
    assert stamp is not None and stamp >= started_at


def test_finishing_a_commit_whose_held_sends_were_delivered_before_the_restart_warns_of_no_undelivered_send(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    """A replacement is cleared off a record that remains only once every send it held was delivered, so the work
    after a commit finished on such a record has nothing held to deliver, and nothing to warn of."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat_id = ChatId(f"agent-{uuid4().hex}")
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        chat_id=chat_id,
        is_call_on_record=False,
        is_next_agent_on_record=True,
        previous_name=f"archived-1-{_DIGEST_CHAT_NAME}-{chat_id}",
        next_agent_events=[_OPENING_TURN],
    )
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        left.manager.stop()

    assert not any("were not all delivered" in line for line in loguru_records)


def _fail_next_agents_watch_once_it_took_its_opening(chat: _RecurringChat, is_failing: threading.Event) -> None:
    """Make the watch of every agent of the chat but its first raise ``OSError`` from the moment a send to it
    landed, while ``is_failing`` stays set: an error no step of a recurrence names, raised once the next agent has
    taken its opening message."""

    def ensure_watcher(agent_info: AgentInfo) -> EventsReader:
        if agent_info.id != chat.chat_id and is_failing.is_set():
            raise OSError("the next agent's transcript cannot be opened")
        return chat.sender.reader(agent_info, _EARLIER_EVENTS)

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        outcome = chat.sender.deliver(agent_info, text, message_id)
        is_failing.set()
        return outcome

    chat.manager.set_handoff_capabilities(
        HandoffCapabilities(ensure_watcher=ensure_watcher, drain_to_composer=lambda agent_info: "", deliver=deliver)
    )


def _watch_and_send_as_the_chat_was_built(chat: _RecurringChat) -> None:
    chat.manager.set_handoff_capabilities(
        HandoffCapabilities(
            ensure_watcher=lambda agent_info: chat.sender.reader(agent_info, _EARLIER_EVENTS),
            drain_to_composer=lambda agent_info: "",
            deliver=chat.sender.deliver,
        )
    )


def _recurring_chat_whose_undo_stuck_after_an_error_no_step_names(
    broadcaster: WebSocketBroadcaster,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mngr: ScriptedMngr,
    is_opening_taken: bool,
) -> tuple[_RecurringChat, RecurrenceCall, RecurrenceCallInFlight]:
    """A key's chat whose call raised an error no step names, once its next agent had taken the opening message or
    before it was sent, and could not destroy that agent; with the call and what the key's entry has in flight. mngr
    destroys again, and the agents are watched and sent to as the chat was built."""
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.manager.note_agent_list_known()
    is_failing = threading.Event()
    if is_opening_taken:
        _fail_next_agents_watch_once_it_took_its_opening(chat, is_failing)
    else:
        is_failing.set()
        _fail_next_agents_watch(chat, is_failing)
    mngr.refuse("destroy", "destroy ")
    call = _digest_call()
    with pytest.raises(OSError, match="the next agent's transcript cannot be opened"):
        chat.manager.new_recurrence(_DIGEST_KEY, call)
    in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    assert in_flight is not None and in_flight.failure is None
    mngr.stop_refusing("destroy")
    _watch_and_send_as_the_chat_was_built(chat)
    return chat, call, in_flight


@pytest.mark.parametrize("is_opening_taken", [True, False], ids=["opening_taken", "no_turn"])
def test_an_undo_stuck_after_an_error_no_step_names_is_settled_at_the_next_start_by_whether_the_opening_was_taken(
    is_opening_taken: bool, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call is left in flight with no answer, so the next start settles it. A next agent that took the opening
    message is the recurrence, and a repeat gets ``started`` on it; one that did not is destroyed, and the repeat
    starts the recurrence on another agent."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, in_flight = _recurring_chat_whose_undo_stuck_after_an_error_no_step_names(
        broadcaster, tmp_path, monkeypatch, mngr, is_opening_taken
    )
    previous = chat.manager.get_agent_by_id(chat.chat_id)
    chat.manager.stop()
    assert previous is not None
    restarted = _restarted_over(
        chat, broadcaster, tmp_path, monkeypatch, mngr, previous_name=previous.name, next_agent_events=[]
    )
    try:
        restarted.start_without_observe()
        wait_until_true(
            lambda: chat.pointer_store.read().chats[_DIGEST_KEY].in_flight is None, 8, "the settle of the call"
        )
        answer_to_the_repeat = _started(restarted.new_recurrence(_DIGEST_KEY, call))
    finally:
        restarted.stop()

    assert answer_to_the_repeat.answer.recurrence == 2
    assert (answer_to_the_repeat.answer.agent_id == in_flight.next_agent_id) is is_opening_taken


@pytest.mark.parametrize("is_opening_taken", [True, False], ids=["opening_taken", "no_turn"])
def test_an_undo_stuck_after_an_error_no_step_names_is_settled_by_the_keys_next_call_as_a_restart_settles_it(
    is_opening_taken: bool, broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call has one ending, whichever process finishes it: the key's next call settles the call left in flight as a
    restart settles it. A next agent that took the opening message is the recurrence, and the repeat gets ``started``
    on it; one that did not is destroyed, and the repeat starts the recurrence on another agent."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat, call, in_flight = _recurring_chat_whose_undo_stuck_after_an_error_no_step_names(
        broadcaster, tmp_path, monkeypatch, mngr, is_opening_taken
    )
    try:
        answer_to_the_repeat = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        chat.manager.stop()

    assert answer_to_the_repeat.answer.recurrence == 2
    assert (answer_to_the_repeat.answer.agent_id == in_flight.next_agent_id) is is_opening_taken


def test_another_call_that_arrives_while_its_key_is_settled_is_refused_converging_and_does_not_wait(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One owner at a time for each key: the settle holds the key, and a call of another request starts no settle of
    its own and is refused at once. Only a repeat of the call being settled waits for it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        previous_name=swap_name(_LEFT_HANDOFF_ID),
        next_agent_events=[_OPENING_TURN],
    )
    held_step = f"rename {left.chat_id} archived-1-"
    mngr.hold("settle", held_step)
    is_held = True
    answers: list[RecurrenceAnswer] = []
    arriving = threading.Thread(
        target=lambda: answers.append(left.manager.new_recurrence(_DIGEST_KEY, _digest_call())), daemon=True
    )
    try:
        left.manager.start_without_observe()
        _wait_until_logged(mngr, held_step)
        arriving.start()
        wait_until_true(lambda: bool(answers), 4, "an answer to the call arriving during the settle")
        mngr.release("settle")
        is_held = False
        _wait_until_no_call_in_flight(left.pointer_store)
    finally:
        if is_held:
            mngr.release("settle")
        left.manager.stop()

    assert _refused(answers[0]).reason is RecurrenceRefusalReason.CONVERGING


def test_a_repeat_of_a_started_call_whose_commit_cannot_write_the_record_is_refused_converging_until_a_settle_can(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call is answered ``started`` and left in flight. A repeat is answered by the settle and not from memory:
    refused ``converging`` while the record still cannot be written, and ``started`` on the same agent once the settle
    has finished the commit."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    chat.manager.note_agent_list_known()
    call = _digest_call()
    mngr.hold("archive", f"rename {chat.chat_id} archived-1-")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, f"rename {chat.chat_id} archived-1-")
        record_store.is_refusing = True
        mngr.release("archive")
        started = _started(answer.result(timeout=30))
        refusal = _refused(chat.manager.new_recurrence(_DIGEST_KEY, call))
        entry_while_unfinished = chat.pointer_store.read().chats[_DIGEST_KEY]
        record_store.is_refusing = False
        answer_to_the_repeat = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        entry_once_finished = chat.pointer_store.read().chats[_DIGEST_KEY]
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert entry_while_unfinished.in_flight is not None and entry_while_unfinished.recurrence == 1
    assert answer_to_the_repeat.answer.agent_id == started.answer.agent_id
    assert (entry_once_finished.in_flight, entry_once_finished.recurrence) == (None, 2)


def test_a_failed_answer_that_could_not_be_written_down_is_not_remembered_and_a_repeat_starts_the_recurrence(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The undo cleared the record and could not write the pointer file, so neither the cleared call nor its
    ``failed`` answer is on disk. The key's next call finds what a restart would: a call only the file names, which
    is cleared with no answer kept, so the repeat starts the recurrence."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    chat.manager.note_agent_list_known()
    pointer_store = chat.pointer_store
    mngr.refuse("cause", "create ")
    mngr.hold("create", "create ")
    call = _digest_call()
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        pointer_store.writes_left = 0
        mngr.release("create")
        _failed(answer.result(timeout=30))
        entry_while_stuck = pointer_store.read().chats[_DIGEST_KEY]
        pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
        mngr.stop_refusing("cause")
        answer_to_the_repeat = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert entry_while_stuck.in_flight is not None and entry_while_stuck.in_flight.failure is None
    assert answer_to_the_repeat.answer.recurrence == 2


def test_a_restart_between_a_commit_and_the_archival_it_could_not_make_ends_with_the_previous_agent_archived(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An archival the commit could not make holds nothing and is not kept: the commit closes the key's entry, and
    the next start archives the previous agent, which the record lists as ended and mngr still lists under another
    name."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    archival_rename = f"rename {chat.chat_id} archived-1-"
    mngr.refuse("archive", archival_rename)
    call = _digest_call()
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, call))
        _wait_until_settled(chat.record_store, chat.chat_id)
        _wait_until_no_call_holds_the_key(chat.manager)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        chat.manager.stop()
    assert previous is not None and "archived_at" not in previous.labels
    entry = chat.pointer_store.read().chats[_DIGEST_KEY]
    mngr.stop_refusing("archive")
    restarted = _restarted_over(chat, broadcaster, tmp_path, monkeypatch, mngr, previous_name=previous.name)
    lines_before = len(mngr.lines())
    try:
        restarted.start_without_observe()
        wait_until_true(
            lambda: (agent := restarted.get_agent_by_id(chat.chat_id)) is not None and "archived_at" in agent.labels,
            8,
            "the previous agent to be archived",
        )
    finally:
        restarted.stop()

    assert entry.in_flight is None and entry.recurrence == 2
    assert entry.last_request is not None and entry.last_request.request_id == call.request_id
    assert entry.last_request.answer == started.answer
    assert any(line.startswith(archival_rename) for line in mngr.lines()[lines_before:])


def test_a_call_arriving_while_the_start_archives_what_its_key_owes_is_refused_and_the_agent_is_renamed_once(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start archives what a key's chat owes under the key's claim, as a call does, so a call arriving meanwhile is
    refused ``converging``, and no two archivals of one agent run at once."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    archival_rename = f"rename {chat.chat_id} archived-1-"
    mngr.refuse("archive", archival_rename)
    try:
        started = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
        current = chat.manager.get_agent_by_id(started.answer.agent_id)
    finally:
        chat.manager.stop()
    assert previous is not None and current is not None
    mngr.stop_refusing("archive")
    listing = [_listed_agent(tmp_path, agent.id, agent.name, dict(agent.labels)) for agent in (previous, current)]
    restarted, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=chat.pointer_store,
        chat_record_store=chat.record_store,
        agent_lister=lambda: listing,
    )
    lines_before = len(mngr.lines())
    mngr.hold("archive", archival_rename)
    try:
        restarted.start_without_observe()
        try:
            wait_until_true(
                lambda: any(line.startswith(archival_rename) for line in mngr.lines()[lines_before:]),
                8,
                "the start's archival of the previous agent",
            )
            refusal = _refused(restarted.new_recurrence(_DIGEST_KEY, _digest_call()))
        finally:
            mngr.release("archive")
        _wait_until_no_call_holds_the_key(restarted)
        archived = restarted.get_agent_by_id(chat.chat_id)
    finally:
        restarted.stop()

    assert refusal.reason is RecurrenceRefusalReason.CONVERGING
    assert len([line for line in mngr.lines()[lines_before:] if line.startswith(archival_rename)]) == 1
    assert archived is not None and "archived_at" in archived.labels


def test_a_restart_that_settles_a_keys_call_archives_what_its_chat_owes_before_the_settle_lets_go(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A settle archives what its key's chat owes as a part of it, under the key's claim. The key's first agent could
    not be archived, and its third call could not write its close; the next start's settle commits that call and
    archives the first agent before it lets go of the key."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.refuse("archive", f"rename {chat.chat_id} archived-1-")
    try:
        second = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        chat.pointer_store.writes_left = _CALL_WRITES_BEFORE_ITS_CLOSE
        third = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        _wait_until_no_call_holds_the_key(chat.manager)
        agents = [
            chat.manager.get_agent_by_id(agent_id)
            for agent_id in (chat.chat_id, second.answer.agent_id, third.answer.agent_id)
        ]
    finally:
        chat.manager.stop()
    entry_left = chat.pointer_store.read().chats[_DIGEST_KEY]
    mngr.stop_refusing("archive")
    chat.pointer_store.writes_left = _WRITES_ENOUGH_FOR_ANY_TEST
    listing = [_listed_agent(tmp_path, agent.id, agent.name, dict(agent.labels)) for agent in agents if agent]
    restarted, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=chat.pointer_store,
        chat_record_store=chat.record_store,
        agent_lister=lambda: listing,
    )
    try:
        restarted.start_without_observe()
        settled = _wait_until_no_call_in_flight(chat.pointer_store)
        _wait_until_no_call_holds_the_key(restarted)
        first_agent = restarted.get_agent_by_id(chat.chat_id)
    finally:
        restarted.stop()

    assert len(listing) == 3
    assert entry_left.in_flight is not None
    assert settled is not None and settled.recurrence == 3
    assert first_agent is not None and "archived_at" in first_agent.labels


def test_a_restart_that_finds_a_call_whose_chat_was_deleted_destroys_its_next_agent_and_drops_the_key(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat deleted under a call takes its key with it. A next agent the call could not destroy leaves the call in
    flight, with no record and no agent of the chat left but that one; the next start's settle destroys it and removes
    the key's entry, as the key's next call does in the process that made it."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        chat.manager.destroy_chat(chat.chat_id)
        mngr.refuse("next", f"destroy {in_flight.next_agent_id}")
        mngr.release("create")
        _failed(answer.result(timeout=30))
        next_agent = chat.manager.get_agent_by_id(in_flight.next_agent_id)
    finally:
        pool.shutdown()
        chat.manager.stop()
    assert next_agent is not None
    assert chat.pointer_store.read().chats[_DIGEST_KEY].in_flight == in_flight
    mngr.stop_refusing("next")
    listing = [_listed_agent(tmp_path, in_flight.next_agent_id, next_agent.name, dict(next_agent.labels))]
    restarted, _store = _recurrence_manager(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr.binary,
        store=chat.pointer_store,
        chat_record_store=chat.record_store,
        agent_lister=lambda: listing,
    )
    try:
        restarted.start_without_observe()
        wait_until_true(lambda: _DIGEST_KEY not in chat.pointer_store.read().chats, 8, "the key to be dropped")
    finally:
        restarted.stop()

    assert mngr.lines().count(f"destroy {in_flight.next_agent_id} --force") == 2


class _UnreadableChatRecordStore(InMemoryChatRecordStore):
    """A store none of whose records can be read, as the file store finds a corrupt record, or one a newer build
    wrote: a read of one raises, and a read of them all leaves them out."""

    def read(self, chat_id: ChatId) -> ChatRecord | None:
        if chat_id in self.record_by_chat_id:
            raise ChatRecordError(f"chat record for {chat_id} is version 3, but this build understands 2")
        return None

    def read_all(self) -> dict[ChatId, ChatRecord]:
        return {}


def test_a_restart_that_cannot_read_the_record_of_a_call_whose_first_agent_is_gone_touches_nothing_and_refuses(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A record that cannot be read is not a deleted chat. A restart finds the chat's record unreadable, its first
    agent no longer listed, and the call's next agent holding its opening turn: the settle destroys nothing and drops
    nothing, the call stays in flight, and a call for the key is refused ``unavailable``."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster,
        tmp_path,
        monkeypatch,
        mngr,
        next_agent_events=[_OPENING_TURN],
        record_store=_UnreadableChatRecordStore(),
        is_previous_agent_listed=False,
    )
    try:
        left.manager.start_without_observe()
        _wait_until_the_keys_settle_lets_go(left.manager)
        lines_after_the_settle = mngr.lines()
        entry_after_the_settle = left.pointer_store.read().chats.get(_DIGEST_KEY)
        next_agent = left.manager.get_agent_by_id(left.next_agent_id)
        answer = left.manager.new_recurrence(_DIGEST_KEY, _digest_call())
    finally:
        left.manager.stop()

    assert lines_after_the_settle == []
    assert entry_after_the_settle == left.entry
    assert next_agent is not None
    assert _refused(answer).reason is RecurrenceRefusalReason.UNAVAILABLE


class _ChatRecordStoreUnreadableForAWhile(InMemoryChatRecordStore):
    """A store none of whose records can be read while ``is_unreadable`` is set, as the file store finds a record
    it cannot read for the moment: a read of one raises, and a read of them all leaves them out."""

    is_unreadable: bool = Field(default=True, description="Whether a read of a record fails")

    def read(self, chat_id: ChatId) -> ChatRecord | None:
        if self.is_unreadable and chat_id in self.record_by_chat_id:
            raise ChatRecordError(f"chat record for {chat_id} is unreadable: resource temporarily unavailable")
        return super().read(chat_id)

    def read_all(self) -> dict[ChatId, ChatRecord]:
        return {} if self.is_unreadable else super().read_all()


def test_a_call_whose_chats_record_reads_again_after_a_start_that_could_not_read_it_settles_and_goes_ahead(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call for the key is refused ``unavailable`` until the chat's record can be read, not until the chat app's next
    start. The start could not read the record, so the key's call is refused while it stays unreadable; once it reads
    again, the key's next call takes it in, settles the call left in flight and starts its recurrence on the same
    chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = _ChatRecordStoreUnreadableForAWhile()
    left = _call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    try:
        left.manager.start_without_observe()
        _wait_until_the_keys_settle_lets_go(left.manager)
        refusal = _refused(left.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
        record_store.is_unreadable = False
        answer = left.manager.new_recurrence(_DIGEST_KEY, _digest_call())
    finally:
        left.manager.stop()

    assert refusal.reason is RecurrenceRefusalReason.UNAVAILABLE
    started = _started(answer)
    assert (started.chat_id, started.answer.recurrence) == (left.chat_id, 2)


def _call_whose_untracked_next_agent_could_not_be_destroyed(
    chat: _RecurringChat, mngr: ScriptedMngr, call: RecurrenceCall
) -> tuple[RecurrenceFailed, RecurrenceCallInFlight]:
    """Run ``call`` on the chat so that its create fails after mngr made the next agent, which the chat app then does
    not track, and the undo's destroy of that agent by its id fails: the call is answered ``failed``, and left in
    flight with that answer written. With the answer, the call in flight."""
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, call)
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        mngr.refuse("made-then-failed", "create ")
        mngr.refuse("next", f"destroy {in_flight.next_agent_id}")
        mngr.release("create")
        failed = _failed(answer.result(timeout=30))
    finally:
        pool.shutdown()
    mngr.stop_refusing("next")
    mngr.stop_refusing("made-then-failed")
    stuck = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
    assert stuck is not None and stuck.failure == failed.answer
    assert chat.manager.get_agent_by_id(in_flight.next_agent_id) is None
    return failed, stuck


def test_a_next_agent_the_chat_app_does_not_track_is_destroyed_by_its_id_when_the_keys_next_call_settles_its_undo(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create that failed may have made the next agent all the same, and the chat app then does not track it. When
    the undo's destroy of it fails, the settle of the key's next call destroys it by its id, whether or not the chat
    app's view holds it, so that no such agent is left."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    call = _digest_call()
    try:
        failed, stuck = _call_whose_untracked_next_agent_could_not_be_destroyed(chat, mngr, call)
        answer_to_the_repeat = chat.manager.new_recurrence(_DIGEST_KEY, call)
    finally:
        chat.manager.stop()

    assert mngr.lines().count(f"destroy {stuck.next_agent_id} --force") == 2
    assert answer_to_the_repeat == failed


def test_a_next_agent_mngr_does_not_list_is_destroyed_by_its_id_when_a_restart_settles_its_undo(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The restart's settle of a call whose create failed after mngr made the next agent, and whose undo could not
    destroy it, destroys it by its id though mngr's listing at the start does not show the half-made agent, as the
    settle of the key's next call does in the process that made the call."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    try:
        failed, stuck = _call_whose_untracked_next_agent_could_not_be_destroyed(chat, mngr, _digest_call())
    finally:
        chat.manager.stop()
    restarted = _restarted_over(
        chat, broadcaster, tmp_path, monkeypatch, mngr, previous_name=swap_name(stuck.handoff_id or "")
    )
    try:
        restarted.start_without_observe()
        settled = _wait_until_no_call_in_flight(chat.pointer_store)
    finally:
        restarted.stop()

    assert mngr.lines().count(f"destroy {stuck.next_agent_id} --force") == 2
    assert settled is not None and settled.last_request is not None
    assert settled.last_request.answer == failed.answer


def test_a_deleted_chats_next_agent_the_chat_app_does_not_track_is_destroyed_by_its_id_when_the_key_is_dropped(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat deleted under a call takes its key with it, and its next agent too. A create that failed after mngr made
    that agent leaves it untracked; when the undo's destroy of it fails, the settle of the key's next call destroys it
    by its id before it drops the key, and the call creates a chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr)
    mngr.hold("create", "create ")
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, "create ")
        in_flight = chat.pointer_store.read().chats[_DIGEST_KEY].in_flight
        assert in_flight is not None
        chat.manager.destroy_chat(chat.chat_id)
        mngr.refuse("made-then-failed", "create ")
        mngr.refuse("next", f"destroy {in_flight.next_agent_id}")
        mngr.release("create")
        _failed(answer.result(timeout=30))
        entry_while_stuck = chat.pointer_store.read().chats.get(_DIGEST_KEY)
        is_next_agent_tracked = chat.manager.get_agent_by_id(in_flight.next_agent_id) is not None
        mngr.stop_refusing("next")
        mngr.stop_refusing("made-then-failed")
        following = _started(chat.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        pool.shutdown()
        chat.manager.stop()

    assert entry_while_stuck is not None and entry_while_stuck.in_flight is not None
    assert not is_next_agent_tracked
    assert mngr.lines().count(f"destroy {in_flight.next_agent_id} --force") == 2
    assert following.answer.is_chat_created and following.chat_id != chat.chat_id


def test_a_recurrence_whose_next_agent_no_listed_agent_precedes_opens_on_no_event(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``opening_event_id`` names the switch event the chat's transcript holds for the call, and is null when it holds
    none. A restart commits a call whose next agent took its opening message while mngr no longer lists the previous
    agent, so the next agent's segment begins the chat's read and no switch marker comes before it: the answer kept for
    a repeat opens on no event."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(
        broadcaster, tmp_path, monkeypatch, mngr, next_agent_events=[_OPENING_TURN], is_previous_agent_listed=False
    )
    try:
        left.manager.start_without_observe()
        settled = _wait_until_no_call_in_flight(left.pointer_store)
        segments = left.manager.get_chat_segments(left.chat_id)
    finally:
        left.manager.stop()

    assert segments is not None and [segment.agent.id for segment in segments] == [left.next_agent_id]
    assert settled is not None and settled.last_request is not None
    answer = settled.last_request.answer
    assert isinstance(answer, StartedRecurrenceAnswer) and answer.recurrence == 2
    assert answer.opening_event_id is None


def test_a_recurrence_whose_record_could_not_move_opens_on_the_switch_its_transcript_will_hold(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``opening_event_id`` names the switch event the chat's transcript holds for the call, or will hold once the
    record has moved. A call commits, but its record cannot be moved: the live caller is answered on the switch, which
    the chat's read does not hold yet, so a routine reading after it reads nothing and waits, never the previous
    recurrence's reply. Once a restart settles the commit, the read holds that switch, with the next agent's segment
    after it, and the answer kept for a repeat opens on it too."""
    mngr = write_scripted_mngr_binary(tmp_path)
    record_store = RefusingChatRecordStore()
    chat = _recurring_chat(broadcaster, tmp_path, monkeypatch, mngr, record_store=record_store)
    archival_rename = f"rename {chat.chat_id} archived-1-"
    mngr.hold("archive", archival_rename)
    pool, answer = _start_recurrence_in_the_background(chat, _digest_call())
    try:
        _wait_until_logged(mngr, archival_rename)
        record_store.is_refusing = True
        mngr.release("archive")
        started = _started(answer.result(timeout=30))
        segments_while_unmoved = chat.manager.get_chat_segments(chat.chat_id)
        previous = chat.manager.get_agent_by_id(chat.chat_id)
    finally:
        pool.shutdown()
        chat.manager.stop()
    assert previous is not None
    record_store.is_refusing = False
    restarted = _restarted_over(
        chat, broadcaster, tmp_path, monkeypatch, mngr, previous_name=previous.name, next_agent_events=[_OPENING_TURN]
    )
    try:
        restarted.start_without_observe()
        settled = _wait_until_no_call_in_flight(chat.pointer_store)
        segments_once_settled = restarted.get_chat_segments(chat.chat_id)
    finally:
        restarted.stop()

    switch_id = agent_switch_event_id(chat.chat_id, 1)
    assert started.answer.opening_event_id == switch_id
    assert segments_while_unmoved is not None
    assert switch_in_read(chat.chat_id, tuple(segment.seq for segment in segments_while_unmoved), 1) is None
    assert segments_once_settled is not None
    found = switch_in_read(chat.chat_id, tuple(segment.seq for segment in segments_once_settled), 1)
    assert found is not None and found.marker_event_id == switch_id
    assert [segment.agent.id for segment in segments_once_settled[found.successor_index :]] == [
        started.answer.agent_id
    ]
    assert settled is not None and settled.last_request is not None
    kept = settled.last_request.answer
    assert isinstance(kept, StartedRecurrenceAnswer) and kept.opening_event_id == switch_id


def test_a_restart_that_undoes_a_call_whose_commit_closed_the_previous_agents_entry_keeps_the_chat_on_that_agent(
    broadcaster: WebSocketBroadcaster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undo puts the chat back as it was before the call. A commit whose archival of the previous agent failed
    closed that agent's entry on the record and could not append the next agent, which mngr then no longer lists: the
    restart's settle undoes the call, reopens the previous agent's entry and leaves that agent unarchived, so the key's
    next call starts recurrence 2 on the same chat."""
    mngr = write_scripted_mngr_binary(tmp_path)
    left = _call_left_in_flight(broadcaster, tmp_path, monkeypatch, mngr, is_previous_entry_closed=True)
    try:
        left.manager.start_without_observe()
        _wait_until_no_call_in_flight(left.pointer_store)
        _wait_until_no_call_holds_the_key(left.manager)
        record = left.record_store.read(left.chat_id)
        archivals = [line for line in mngr.lines() if line.startswith(f"rename {left.chat_id} archived-")]
        answer = _started(left.manager.new_recurrence(_DIGEST_KEY, _digest_call()))
    finally:
        left.manager.stop()

    assert record is not None and record.handoff is None
    assert record.active_entry is not None and record.active_entry.agent_id == left.chat_id
    assert archivals == []
    assert (answer.chat_id, answer.answer.recurrence) == (left.chat_id, 2)
