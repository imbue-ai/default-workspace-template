"""The chat app's Flask app: the chat pages, their API, and the chat's WebSocket.

Every chat renders inside an iframe at the registered ``chat`` origin (the desktop interface,
``docs/system/blueprint/desktop-interface/``), served by this process at its own port; the shell
knows the chat only as an app with pages, and reaches it only through the browser-side contract and the messages
this app's manifest registers for (``focus_chat.py``).
"""

import html
import json
import queue
import re
import threading
import time
from collections.abc import Callable
from collections.abc import Iterator
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Final
from typing import TypeVar
from typing import assert_never
from uuid import uuid4

import httpx
from agent_memory.data_types import RemovedNote
from app_manifest.built_assets import send_built_asset
from app_manifest.content_security_policy import attach_document_policy
from app_manifest.manifest import describe_validation_error
from app_manifest.primitives import AppName
from app_manifest.registry import APP_CONTRACT_ROUTE
from app_manifest.registry import SHELL_APP_CONTRACT_PATH
from app_manifest.registry import read_origin_label
from app_manifest.registry_location import registry_path
from disk_headroom.full import is_disk_full_error
from flask import Flask
from flask import Response
from flask import current_app
from flask import request
from flask import send_file
from flask.ctx import AppContext
from loguru import logger as _loguru_logger
from onboarding_activity.markers import Marker
from pydantic import Field
from pydantic import ValidationError
from simple_websocket import ConnectionClosed
from werkzeug.exceptions import NotFound
from workspace_layout.primitives import BubbleKind
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WORKSPACE_AGENT_PARTICIPANT_KEY
from workspace_layout.shell_url import shell_base_url
from workspace_themes.flask_routes import THEME_STATIC_ROUTE_TABLE
from workspace_themes.flask_routes import register_workspace_theme_route

from imbue.app_sdk.api_schema import AlternateResponse
from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.api_schema import ErrorResponse
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import SchemalessRoute
from imbue.app_sdk.api_schema import merge_route_tables
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.app_sdk.errors import InvalidIdentityValueError
from imbue.app_sdk.errors import InvalidRequestBodyError
from imbue.app_sdk.identity import RequestIdentity
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import participant_key_of
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.chat import accounts_endpoints
from imbue.chat import cloud_connections_endpoints
from imbue.chat import focus_chat
from imbue.chat import keybindings_endpoints
from imbue.chat import latchkey_endpoints
from imbue.chat import memory_endpoints
from imbue.chat import mentions_endpoints
from imbue.chat import new_chat_pointer
from imbue.chat import secret_requests_endpoints
from imbue.chat.account_labels import account_id_of
from imbue.chat.accounts import AccountError
from imbue.chat.accounts import account_exists
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import CompactionCause
from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.agent_discovery import AGENT_START_FAILED_SEND_FAILURE_KIND
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import AgentStartFailedError
from imbue.chat.agent_discovery import COMPACT_UNAVAILABLE_SEND_FAILURE_KIND
from imbue.chat.agent_discovery import COMPACT_WHILE_BUSY_DETAIL
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.agent_discovery import agent_tmux_session_name
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.agent_discovery import start_agent
from imbue.chat.agent_discovery import start_agent_for_send
from imbue.chat.agent_manager import AgentManager
from imbue.chat.agent_manager import CHAT_CREATION_WAIT_TIMEOUT_SECONDS
from imbue.chat.agent_manager import HandoffCapabilities
from imbue.chat.agent_manager import agent_kind
from imbue.chat.api_models import HarnessCatalogEntry
from imbue.chat.api_models import HarnessCatalogsResponse
from imbue.chat.attachments import delete_upload
from imbue.chat.attachments import get_chat_uploads_directory
from imbue.chat.attachments import get_uploads_directory
from imbue.chat.attachments import resolve_upload_path
from imbue.chat.attachments import store_uploaded_file
from imbue.chat.authors import AuthorAnnotation
from imbue.chat.authors import author_prefix
from imbue.chat.authors import is_unprefixable_input
from imbue.chat.authors import new_author_annotation
from imbue.chat.authors import prefix_safe_name
from imbue.chat.background_tasks import unreported_runner_ends_notice
from imbue.chat.build_app_request import with_build_app_request_block
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_fast_mode import ChatFastModeState
from imbue.chat.chat_handoffs import converging_detail
from imbue.chat.chat_handoffs import is_genuine_user_turn
from imbue.chat.chat_intakes import APP_CHAT_LABEL
from imbue.chat.chat_intakes import app_chat_hint
from imbue.chat.chat_intakes import app_chat_prefill
from imbue.chat.chat_intakes import app_chat_title
from imbue.chat.chat_intakes import chat_id_selected_by_window_path
from imbue.chat.chat_intakes import intake_path
from imbue.chat.chat_intakes import most_recently_messaged_chat_id
from imbue.chat.chat_recurrences import InvalidRecurrenceRequestError
from imbue.chat.chat_recurrences import RecurrenceAnswer
from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceFailed
from imbue.chat.chat_recurrences import RecurrenceInterruptedError
from imbue.chat.chat_recurrences import RecurrenceNotReadyError
from imbue.chat.chat_recurrences import RecurrenceRefused
from imbue.chat.chat_recurrences import RecurrenceStarted
from imbue.chat.chat_settings import ChatSettings
from imbue.chat.chat_settings import SuggestionSettingsUpdate
from imbue.chat.chat_transcript import ChatTranscript
from imbue.chat.chat_transcript import TranscriptSegment
from imbue.chat.chat_transcript import recurrence_membership_of_labels
from imbue.chat.client_activity import is_client_activity_reportable
from imbue.chat.client_activity import record_client_message_activity
from imbue.chat.client_activity import report_first_chat_suggestion
from imbue.chat.cloud_connections_bridge import ChatSendRefusedError
from imbue.chat.cloud_connections_bridge import CloudConnectionsChatBridge
from imbue.chat.compaction_status import compact_command_instructions
from imbue.chat.compaction_status import is_compact_command
from imbue.chat.compaction_status import is_context_compacted_event
from imbue.chat.config import Config
from imbue.chat.dictation_note import without_dictation_notes
from imbue.chat.documents import document_response
from imbue.chat.documents import html_response
from imbue.chat.documents import inject_base_path_meta_tag
from imbue.chat.documents import inject_chat_identity_meta_tags
from imbue.chat.documents import inject_chat_kind_meta_tag
from imbue.chat.documents import inject_chat_welcome_meta_tag
from imbue.chat.documents import inject_hostname_meta_tag
from imbue.chat.documents import inject_plugin_script_tags
from imbue.chat.documents import inject_primary_agent_id_meta_tag
from imbue.chat.documents import inject_terminal_label_meta_tag
from imbue.chat.errors import ChatAppError
from imbue.chat.event_queues import AgentEventQueues
from imbue.chat.file_serving import serve_image_bytes
from imbue.chat.file_serving import try_serve_file
from imbue.chat.first_boot_welcome import OWES_WELCOME_CHAT_RELATIVE_PATH
from imbue.chat.first_boot_welcome import hand_over_to_first_chat
from imbue.chat.harnesses.account_binding import BindingError
from imbue.chat.harnesses.binding import resolve_binding
from imbue.chat.harnesses.claude import auth_endpoints
from imbue.chat.harnesses.interrupt import restart_drain
from imbue.chat.harnesses.lanes import HARNESS_LABEL
from imbue.chat.harnesses.message_display import split_background_task_reports
from imbue.chat.harnesses.model import InvalidModelPickError
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import validate_model_pick
from imbue.chat.harnesses.registry import ComposerCompactHandling
from imbue.chat.harnesses.registry import HARNESS_SPECS
from imbue.chat.harnesses.registry import build_resolver
from imbue.chat.harnesses.registry import get_catalog
from imbue.chat.harnesses.registry import get_harness_spec
from imbue.chat.harnesses.session import AgentHarnessSession
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session_watcher import AgentSessionWatcher
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.identity import forbid_unless_inside_the_workspace
from imbue.chat.identity import request_identity
from imbue.chat.identity import request_participant
from imbue.chat.limit_retry import LimitRetryRefusedError
from imbue.chat.mention_parser import MentionTarget
from imbue.chat.mention_parser import mentioned_people
from imbue.chat.mentions import BackgroundMentionDeliverer
from imbue.chat.mentions import MentionHandler
from imbue.chat.mentions_endpoints import requester_mention_keys
from imbue.chat.models import AgentCreationError
from imbue.chat.models import AgentDestroyError
from imbue.chat.models import AgentFilesInterruptResponse
from imbue.chat.models import AgentFilesUpgrade
from imbue.chat.models import AgentListItem
from imbue.chat.models import AgentListResponse
from imbue.chat.models import AgentNameConflictError
from imbue.chat.models import AgentRenameError
from imbue.chat.models import AgentRestartError
from imbue.chat.models import AgentStopError
from imbue.chat.models import AttachmentError
from imbue.chat.models import AttachmentUploadResponse
from imbue.chat.models import AutocompactStateResponse
from imbue.chat.models import ChatConvergingError
from imbue.chat.models import ChatListResponse
from imbue.chat.models import ChatNotificationRequest
from imbue.chat.models import ChatPartlyDestroyedError
from imbue.chat.models import ChatSegmentInfo
from imbue.chat.models import ChatSettingsResponse
from imbue.chat.models import ChatSnapshot
from imbue.chat.models import ChatSuggestionsResponse
from imbue.chat.models import ChatWatchersResponse
from imbue.chat.models import ConvergingResponse
from imbue.chat.models import CreateChatRequest
from imbue.chat.models import CreateChatResponse
from imbue.chat.models import CreatedChat
from imbue.chat.models import CurrentRecurrence
from imbue.chat.models import DestroyAgentResponse
from imbue.chat.models import DrainToComposerResponse
from imbue.chat.models import FastModeStateResponse
from imbue.chat.models import FirstChatHandover
from imbue.chat.models import FirstChatHandoverResponse
from imbue.chat.models import HandoffCancelResponse
from imbue.chat.models import HandoffError
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HandoffRetryRequest
from imbue.chat.models import HandoffRetryResponse
from imbue.chat.models import HandoffState
from imbue.chat.models import HealthResponse
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import HeldSendResponse
from imbue.chat.models import IntakeApplyRequest
from imbue.chat.models import IntakeApplyResponse
from imbue.chat.models import IntakeRefusalResponse
from imbue.chat.models import IntakeRequest
from imbue.chat.models import IntakeResponse
from imbue.chat.models import IntakeRetryAdvice
from imbue.chat.models import IntakeTarget
from imbue.chat.models import InterruptAgentRequest
from imbue.chat.models import InterruptAgentResponse
from imbue.chat.models import InterruptBusyResponse
from imbue.chat.models import InvalidRecurrenceResponse
from imbue.chat.models import LimitRetryRequest
from imbue.chat.models import LimitRetryResponse
from imbue.chat.models import MeResponse
from imbue.chat.models import ModelOptionsResponse
from imbue.chat.models import NewChatSuggestionsResponse
from imbue.chat.models import NewRecurrenceRequest
from imbue.chat.models import NoProviderAccountError
from imbue.chat.models import OkResponse
from imbue.chat.models import ParticipantsResponse
from imbue.chat.models import PendingIntakeView
from imbue.chat.models import PoweredByResponse
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatPhase
from imbue.chat.models import RecurringChatKeyRemoved
from imbue.chat.models import RefusedRecurrenceResponse
from imbue.chat.models import RenameChatRequest
from imbue.chat.models import RenameChatResponse
from imbue.chat.models import RenameRefusalResponse
from imbue.chat.models import ScreenCaptureResponse
from imbue.chat.models import SendFailureResponse
from imbue.chat.models import SendMessageRequest
from imbue.chat.models import SendMessageResponse
from imbue.chat.models import SetLaunchChoiceRequest
from imbue.chat.models import SetModelChoiceRequest
from imbue.chat.models import ShoulderTapAtomicResponse
from imbue.chat.models import SignedOutAccountError
from imbue.chat.models import StartAgentResponse
from imbue.chat.models import StartedRecurrenceResponse
from imbue.chat.models import StopAgentResponse
from imbue.chat.models import SwitchChatRequest
from imbue.chat.models import SwitchChatResponse
from imbue.chat.models import parse_subagent_key
from imbue.chat.naming import canonical_agent_name
from imbue.chat.naming import is_name_conflict
from imbue.chat.new_chat_suggestions import offered_new_chat_suggestions
from imbue.chat.new_chat_suggestions import read_marker
from imbue.chat.new_chat_suggestions import read_new_chat_facts
from imbue.chat.new_chat_suggestions import reason_no_new_chat_suggestions
from imbue.chat.onboarding_markers import set_onboarding_marker
from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceState
from imbue.chat.primitives import AGENT_ID_PATTERN
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatKind
from imbue.chat.primitives import parse_chat_ref
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import InvalidRecurringChatKeyError
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.removed_memories import with_removed_memories_block
from imbue.chat.removed_memories import without_context_blocks
from imbue.chat.request_helpers import answer_chat_app_error
from imbue.chat.request_helpers import answer_disk_full
from imbue.chat.request_helpers import handle_unhandled_exception
from imbue.chat.request_helpers import json_response
from imbue.chat.request_helpers import refusal_answer
from imbue.chat.request_helpers import refusal_response
from imbue.chat.request_helpers import require_loopback
from imbue.chat.request_helpers import require_program_in_the_workspace
from imbue.chat.secret_requests import ChatLookup
from imbue.chat.secret_requests import NoticeDeliveryError
from imbue.chat.secret_requests import SecretRequestChatBridge
from imbue.chat.send_ledger import RepeatedSendOutcomeUnknownError
from imbue.chat.send_ledger import SendStillUnderWayError
from imbue.chat.state import ChatAppState
from imbue.chat.state import attach_state
from imbue.chat.state import get_state
from imbue.chat.suggestions import SuggestionPlacement
from imbue.chat.ws_broadcaster import chats_updated_message
from imbue.chat.ws_broadcaster import provisional_chat_completed_message
from imbue.chat.ws_broadcaster import provisional_chat_created_message
from imbue.chat.wsgi import build_sock
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure
from imbue.mngr.errors import AgentNotFoundError
from imbue.mngr.errors import MngrError
from imbue.mngr.errors import SendFailureKind
from imbue.mngr.primitives import AgentId

logger = _loguru_logger

# The vite build's chat entry: the document the chat's own static/ directory serves, beside its
# assets/ and favicon.
CHAT_DOCUMENT_FILENAME: Final[str] = "chat.html"
# The chat root (the chat list beside an inner chat frame), the vite build's second page.
ROOT_DOCUMENT_FILENAME: Final[str] = "root.html"


# The page kit's stylesheet (docs/system/design-system.md), which the shell builds beside the app contract.
PAGE_KIT_STYLESHEET_NAME: Final[str] = "workspace_theme.css"
PAGE_KIT_STYLESHEET_ROUTE: Final[str] = f"/_static/{PAGE_KIT_STYLESHEET_NAME}"

# What the chat origin's page says when its bundle is missing.
CHAT_NOT_BUILT_SENTENCE: Final[str] = "Chat isn't available in this workspace right now."


def _chat_not_built_page() -> Response:
    """What the chat origin answers when its bundle is missing: the shared in-page failure state, drawn by the shell's
    built app contract and styled by its page kit, both of which this origin serves. It offers "Report a bug" once the
    shell's handshake says Imbue Studio opens a bug report here. No agent is offered: starting one opens this same
    chat page."""
    failure = {"message": CHAT_NOT_BUILT_SENTENCE, "details": None, "isHelpOwed": True}
    return document_response(
        _failure_state_page(failure, action_script="null", is_agent_withheld=True), is_frontend_built=False
    )


def _failure_state_page(failure: dict[str, object], action_script: str, is_agent_withheld: bool) -> str:
    """A whole page that is the in-page failure state for ``failure`` (a ``ShownFailure``), with ``action_script``,
    a JavaScript expression for its own action (or ``null``)."""
    root_path = (request.script_root or "").rstrip("/")
    contract_url = json.dumps(f"{root_path}{APP_CONTRACT_ROUTE}").replace("<", "\\u003c")
    stylesheet_href = html.escape(f"{root_path}{PAGE_KIT_STYLESHEET_ROUTE}", quote=True)
    state = json.dumps(failure).replace("<", "\\u003c")
    withheld = "true" if is_agent_withheld else "false"
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>Chat</title>'
        f'<link rel="stylesheet" href="{stylesheet_href}"></head>'
        '<body><div id="failed"></div>'
        # A static import, so the module runs before the frame's load event, which is when the shell greets it.
        '<script type="module">'
        f"import {{ connectToShell, mountFailureState }} from {contract_url};"
        "let failed = null;"
        "const connection = connectToShell({ onHandshake: () => failed?.redraw() });"
        'failed = mountFailureState(document.getElementById("failed"), connection, '
        # The state is the page's only content, so it is centred in the window.
        f"{{ failure: {state}, action: {action_script}, isAgentWithheld: {withheld}, fillsWindow: true }});"
        "</script>"
        "</body></html>"
    )


def _serve_page_kit_stylesheet() -> Response:
    """The page kit's stylesheet, which the shell builds beside the app contract, for the pages this app writes whole;
    404 when the shell is not built."""
    stylesheet_path = SHELL_APP_CONTRACT_PATH.parent / PAGE_KIT_STYLESHEET_NAME
    if not stylesheet_path.is_file():
        error = ErrorResponse(detail=f"the workspace shell's frontend is not built: {stylesheet_path} is missing")
        return json_response(error.model_dump(), status_code=404)
    return send_file(stylesheet_path.absolute(), mimetype="text/css")


def _serve_app_contract() -> Response:
    """The shell's built app contract module, served from this origin for the not-built page (a module import
    across origins is a fetch without cookies, which the forwarder refuses); 404 when the shell is not built either."""
    if not SHELL_APP_CONTRACT_PATH.is_file():
        error = ErrorResponse(
            detail=f"the workspace shell's frontend is not built: {SHELL_APP_CONTRACT_PATH} is missing"
        )
        return json_response(error.model_dump(), status_code=404)
    return send_file(SHELL_APP_CONTRACT_PATH.absolute(), mimetype="text/javascript")


def _not_part_of_chat_page() -> Response:
    """What a saved or restored address the chat no longer serves gets: a page, not a data body, with a way back."""
    root_path = (request.script_root or "").rstrip("/")
    back = json.dumps(f"{root_path}/").replace("<", "\\u003c")
    failure = {"message": "This page isn't part of chat.", "details": None, "isHelpOwed": False}
    action = f'{{ label: "Back to the chat", onclick: () => location.assign({back}) }}'
    return html_response(_failure_state_page(failure, action_script=action, is_agent_withheld=False), status_code=404)


def _find_active_agent(chat_id: str) -> AgentInfo | None:
    """The agent a chat runs on, from the AgentManager's already-loaded state; None for an id that names no chat."""
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return None
    agent_manager: AgentManager = get_state().agent_manager
    return agent_manager.get_active_agent_info(parsed)


# What a refused create says when its reason has no wording of its own.
CHAT_NOT_STARTED_SENTENCE: Final[str] = "This chat couldn't be started."
# The kind a refusal for a chat the app does not know carries, so a page can offer a new chat in place of a retry.
CHAT_GONE_KIND: Final[str] = "chat_gone"
# What an intake (text sent from outside a chat page) says for a chat the app does not know.
INTAKE_CHAT_GONE_SENTENCE: Final[str] = "That chat is no longer here. Pick another chat, or start a new one."
# What an intake says for text its chat would not take, and before the chat app has read its agent list. Neither says
# when to send it again: the answer's ``retry_advice`` does, for a caller with no Try again of its own beside it.
INTAKE_NOT_TAKEN_SENTENCE: Final[str] = "Chat couldn't take this."
INTAKE_CHAT_STARTING_SENTENCE: Final[str] = "Chat is still starting in this workspace."
# The kinds of the refusal before the agent list is read: still starting, or the list could not be read at all.
CHAT_STARTING_KIND: Final[str] = "chat_starting"
AGENT_LIST_UNREADABLE_KIND: Final[str] = "agent_list_unreadable"
# The composer's sentence while the chat app has not read its agent list yet.
WORKSPACE_STARTING_SENTENCE: Final[str] = "This workspace is still starting up."
AGENT_LIST_UNREADABLE_SENTENCE: Final[str] = "Chat couldn't load this workspace's chats."


def _chat_not_found_error(chat_id: str) -> ErrorResponse:
    return refusal_answer(
        f"Chat '{chat_id}' not found",
        user_facing_message="This chat is no longer here.",
        kind=CHAT_GONE_KIND,
        is_routine=True,
    )


def _chat_not_found_response(chat_id: str) -> Response:
    return model_response(_chat_not_found_error(chat_id), 404)


# A send's sentence for a chat the app does not know: the message went back into the composer it was typed in.
SEND_TO_GONE_CHAT_SENTENCE: Final[str] = (
    "This chat is no longer here. It was deleted. Your message is still in the box, so you can paste it into a "
    "new chat."
)


def _send_to_gone_chat_error(chat_id: str) -> ErrorResponse:
    return refusal_answer(
        f"Chat '{chat_id}' not found",
        user_facing_message=SEND_TO_GONE_CHAT_SENTENCE,
        kind=CHAT_GONE_KIND,
        is_routine=True,
    )


def _send_to_gone_chat_response(chat_id: str) -> Response:
    return model_response(_send_to_gone_chat_error(chat_id), 404)


def _agent_list_not_known_answer(starting_sentence: str = WORKSPACE_STARTING_SENTENCE) -> ErrorResponse:
    """What a route answers (a 503) before the agent list is read: a wait while the chat app starts, or, once its first
    listing failed and the agent observer is down too, a list nothing is going to bring."""
    if get_state().agent_manager.is_agent_list_unreadable():
        return refusal_answer(
            "The chat app could not list its agents from mngr, and the agent observer is not running.",
            user_facing_message=AGENT_LIST_UNREADABLE_SENTENCE,
            kind=AGENT_LIST_UNREADABLE_KIND,
        )
    return refusal_answer(
        "The chat app has not read its agent list from mngr yet; try again shortly.",
        user_facing_message=starting_sentence,
        kind=CHAT_STARTING_KIND,
        is_routine=True,
    )


def _agent_list_not_known_response(starting_sentence: str = WORKSPACE_STARTING_SENTENCE) -> Response:
    return model_response(_agent_list_not_known_answer(starting_sentence), 503)


def _converging_response(handoff: HandoffState) -> Response:
    detail = converging_detail(handoff.phase, handoff.target_label)
    return model_response(
        ConvergingResponse(detail=detail, user_facing_message=detail, routine=True, phase=handoff.phase), 409
    )


def _converging_refusal(error: ChatConvergingError) -> Response:
    """A verb refused while the chat is in the middle of a switch: the chat is working as it should, and the sentence
    says what to wait for."""
    return refusal_response(str(error), 409, user_facing_message=str(error), is_routine=True)


def _handoff_refusal(error: HandoffError) -> Response:
    return refusal_response(
        str(error), 400, user_facing_message=error.user_facing_message, kind=error.kind, is_routine=error.is_routine
    )


def _wait_for_landed_switch(chat_id: str) -> None:
    """Hold a request to a chat whose handoff has landed until the deliveries to its successor are done.

    The successor is already the chat's agent then, so the page offers it the ordinary verbs; the wait keeps
    one of them (an interrupt restarts the agent) from racing a delivery the switch still owes it.
    """
    parsed = parse_chat_ref(chat_id)
    if parsed is not None:
        get_state().agent_manager.wait_for_landed_switch(parsed, LANDED_SWITCH_WAIT_TIMEOUT_SECONDS)


def _refuse_while_converging(chat_id: str) -> Response | None:
    """The 409 every verb but destroy and message answers while the chat converges (spec 4.4), or None."""
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return None
    handoff = get_state().agent_manager.get_handoff_state(parsed)
    if handoff is None:
        return None
    return _converging_response(handoff)


_RestartedT = TypeVar("_RestartedT")


def _restart_chat_agent(chat_id: str, restart: Callable[[AgentInfo], _RestartedT]) -> _RestartedT | Response:
    """Every restart of a chat's agent that a request asks for (an interrupt, a queue flush, Stop, a taken offer of
    cloud connections) runs ``restart`` through here: refused with the converging 409 while a switch is in flight on
    the chat, in flight for the chat's recurrence calls until ``restart`` returns, and given the agent the chat has
    once it is in flight, which ``restart`` restarts by its id. A chat with no agent by then is a 404."""
    with get_state().agent_manager.restarting_on_request(ChatId(chat_id)) as switch:
        if switch is not None:
            return _converging_response(switch)
        agent_info = _find_active_agent(chat_id)
        if agent_info is None:
            return _chat_not_found_response(chat_id)
        return restart(agent_info)


# How long a request to a chat whose handoff has landed waits for the deliveries to its successor. Each delivery
# is a send the successor confirms within seconds; past this the request is refused as converging.
LANDED_SWITCH_WAIT_TIMEOUT_SECONDS: Final[float] = 60.0

# Default number of events for tail-first loading
_DEFAULT_TAIL_COUNT = 50


def _get_event_detail(chat_id: str, event_id: str) -> Response:
    """The full deferred payloads for one event: tool input(s), tool output, thinking.

    Resident events are payload-free (the wire contract in ``harnesses/events``); this is
    the on-demand read behind expanding a tool row or a thinking disclosure. The read is
    stateless -- the watcher re-reads the source line (or re-queries agy's store) and
    nothing is cached backend-side; only the frontend may cache what it fetched. When the
    recorded byte range went stale the watcher falls back to scanning the source for the
    event's own identity; only if that also fails does this answer 404, which the frontend
    renders as a quiet "payload no longer available" placeholder.
    """
    transcript = _chat_transcript(chat_id)
    if transcript is None:
        return _chat_not_found_response(chat_id)
    detail = transcript.get_event_detail(event_id)
    if detail is None:
        return error_response(f"Payload for event '{event_id}' is no longer available", 404)
    return json_response({"event_id": event_id, **detail})


def _get_event_image(chat_id: str, event_id: str, index: int) -> Response:
    """Image ``index`` of a tool result's output: what a result's ``image_count`` counts.

    Re-read from the harness's own transcript like the detail read; ``?download`` sends it as
    an attachment (the lightbox's Download).
    """
    transcript = _chat_transcript(chat_id)
    if transcript is None:
        return _chat_not_found_response(chat_id)
    image = transcript.get_event_image(event_id, index)
    if image is None:
        return error_response(f"Image {index} of event '{event_id}' is not available", 404)
    extension = image.media_type.removeprefix("image/").replace("jpeg", "jpg")
    return serve_image_bytes(
        image.data, image.media_type, f"image-{index + 1}.{extension}", is_download="download" in request.args
    )


def _segment_reader(state: ChatAppState, segment: ChatSegmentInfo) -> TranscriptReader:
    """The reader of one segment: the active agent's watcher, or an archived agent's loader."""
    if segment.is_active:
        return state.get_or_create_watcher(segment.agent)
    return state.get_or_create_loader(segment.agent)


def _chat_transcript(chat_id: str) -> ChatTranscript | None:
    """The transcript of the chat a request names (``chat_transcript_of``), or None for one the app does not list."""
    parsed = parse_chat_ref(chat_id)
    return None if parsed is None else chat_transcript_of(get_state(), parsed)


def chat_transcript_of(state: ChatAppState, chat_id: ChatId) -> ChatTranscript | None:
    """The chat's transcript over every segment the record names, or None for a chat the app does not list.

    The live segment reads through its watcher (built here if need be, so a chat's first
    read starts tailing it); an archived segment reads through the loader the state already
    holds, or loads on the first read that reaches into it.
    """
    segments = state.agent_manager.get_chat_segments(chat_id)
    if segments is None:
        return None
    info_by_agent_id = {segment.agent.id: segment for segment in segments}
    reader_by_agent_id: dict[str, TranscriptReader] = {}
    for segment in segments:
        resident: TranscriptReader | None = (
            state.get_or_create_watcher(segment.agent)
            if segment.is_active
            else state.get_resident_loader(segment.agent.id)
        )
        if resident is not None:
            reader_by_agent_id[segment.agent.id] = resident
    return ChatTranscript.build(
        chat_id,
        tuple(
            TranscriptSegment(
                agent_id=segment.agent.id,
                harness=segment.agent.harness,
                seq=segment.seq,
                recorded_event_count=segment.recorded_event_count,
                ended_at=segment.ended_at,
                opening_message_id=segment.opening_message_id,
                opening_message=segment.opening_message,
                is_fresh_start=segment.is_fresh_start,
                recurrence=recurrence_membership_of_labels(segment.agent.id, segment.agent.labels),
                started_at=segment.started_at,
            )
            for segment in segments
        ),
        reader_by_agent_id,
        lambda transcript_segment: _segment_reader(state, info_by_agent_id[transcript_segment.agent_id]),
    )


def publish_switch(
    state: ChatAppState, chat_id: ChatId, retiring_seq: int, append_successor: Callable[[], object]
) -> None:
    """Append a switch's successor to the chat's record, then stream the chat's transcript from the switch's marker
    on, as a read of the chat holds it: the marker, then every event of the successor's so far."""
    state.stream_switch(chat_id, append_successor, lambda: _read_chat_from_switch(state, chat_id, retiring_seq))


def _read_chat_from_switch(state: ChatAppState, chat_id: ChatId, retiring_seq: int) -> list[dict[str, Any]]:
    transcript = chat_transcript_of(state, chat_id)
    if transcript is None:
        return []
    offset = transcript.get_switch_offset(retiring_seq)
    if offset < 0:
        logger.warning("Chat {}: a read of it has no agent after seq {}; nothing is streamed", chat_id, retiring_seq)
        return []
    return transcript.get_events_at_offset(offset, transcript.get_total_event_count() - offset)


def read_chat_tail_events(state: ChatAppState, chat_id: ChatId, limit: int) -> list[dict[str, Any]] | None:
    """The newest ``limit`` events of the chat's transcript, as its pages read them; None for a chat the app does
    not list."""
    transcript = chat_transcript_of(state, chat_id)
    return None if transcript is None else transcript.get_tail_events(limit)


def _get_events(chat_id: str) -> Response:
    """Get a chat's events. Supports tail-first loading and backfill."""
    transcript = _chat_transcript(chat_id)
    if transcript is None:
        return _chat_not_found_response(chat_id)

    before_event_id = request.args.get("before")
    after_event_id = request.args.get("after")
    offset_str = request.args.get("offset")
    limit_str = request.args.get("limit", str(_DEFAULT_TAIL_COUNT))
    try:
        limit = int(limit_str)
    except ValueError:
        limit = _DEFAULT_TAIL_COUNT
    # A non-positive limit would defeat the window cap and break slicing, so fall
    # back to the default.
    if limit <= 0:
        limit = _DEFAULT_TAIL_COUNT

    if before_event_id:
        # Page older: the `limit` events immediately before the cursor.
        events = transcript.get_backfill_events(before_event_id, limit)
    elif after_event_id:
        # Page newer: the `limit` events immediately after the cursor (used when
        # the loaded window has been moved off the live tail by a jump).
        events = transcript.get_forward_events(after_event_id, limit)
    elif offset_str is not None:
        # Jump: a `limit`-event window starting at an arbitrary global index, so
        # the client can land at a far scroll position in one bounded read.
        try:
            offset = int(offset_str)
        except ValueError:
            offset = 0
        events = transcript.get_events_at_offset(offset, limit)
    else:
        # Initial load: the newest `limit` events (the live tail). Bounded read
        # from the end; the client pages/jumps from here.
        events = transcript.get_tail_events(limit)
    get_state().authors.stamp_events(ChatId(chat_id), events)

    # `total` is the full transcript length and `offset` is the global index of the
    # first returned event. Together they place the loaded window in the whole
    # conversation, so the client sizes the scrollbar for the full length and
    # derives whether more history exists above (offset > 0) and below
    # (offset + len < total) -- no separate has_more flag needed. `history_missing` says part of
    # the chat's history was deleted, so the page can say so rather than show less without a word.
    total = transcript.get_total_event_count()
    offset = transcript.get_event_offset(events[0]["event_id"]) if events else total
    return json_response(
        {"events": events, "offset": offset, "total": total, "history_missing": transcript.is_history_missing()}
    )


def _stream_filtered_events(
    chat_id: str,
    event_queues: AgentEventQueues,
    event_queue: "queue.Queue[dict[str, Any] | None]",
    should_forward: Callable[[dict[str, Any]], bool],
) -> Iterator[str]:
    """Yield SSE frames for queued events that pass ``should_forward``.

    Shared by the main agent stream and the per-subagent stream, which differ
    only in which events they keep: the main stream drops subagent-session
    events (they belong to the per-subagent stream, and would otherwise render
    the subagent's own prompt and tool calls inline in the parent thread),
    while the subagent stream keeps only its own session. Filtered-out events
    do not reset the keepalive counter. A ``None`` from the queue (shutdown
    sentinel) ends the stream.
    """
    keepalive_counter = 0
    _loguru_logger.info("SSE stream opened for chat {} (conn {})", chat_id, id(event_queue))
    close_reason = "event-queues shutdown"
    try:
        while not event_queues.is_shutdown:
            try:
                event = event_queue.get(timeout=1)
                if event is None:
                    close_reason = "queue shutdown sentinel"
                    break
                if not should_forward(event):
                    continue
                keepalive_counter = 0
                yield f"data: {json.dumps(event)}\n\n"
            except queue.Empty:
                keepalive_counter += 1
                if keepalive_counter >= 8:
                    keepalive_counter = 0
                    yield ": keepalive\n\n"
    except GeneratorExit:
        close_reason = "client disconnected"
    finally:
        _loguru_logger.info(
            "SSE stream closed for chat {} (conn {}, reason: {})", chat_id, id(event_queue), close_reason
        )
        event_queues.unregister(chat_id, event_queue)


def _sse_response(
    state: ChatAppState,
    chat_id: str,
    event_queue: "queue.Queue[dict[str, Any] | None]",
    should_forward: Callable[[dict[str, Any]], bool],
) -> Response:
    """Stream the events queued on ``event_queue`` that pass ``should_forward``, unregistering the stream
    and releasing stopped chats nobody streams once the server closes the response.

    The release runs from the response's close, which the server calls on the request thread,
    rather than from the generator's ``finally``: a GC sweep can finalize an abandoned generator on
    any thread, including one holding a lock the release takes. The close unregisters the stream
    too, since a generator closed before its first frame (a HEAD request) never runs its
    ``finally``.
    """
    response = Response(
        _stream_filtered_events(chat_id, state.event_queues, event_queue, should_forward),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    response.call_on_close(lambda: _end_closed_stream(state, chat_id, event_queue))
    return response


def _end_closed_stream(state: ChatAppState, chat_id: str, event_queue: "queue.Queue[dict[str, Any] | None]") -> None:
    state.event_queues.unregister(chat_id, event_queue)
    if not state.event_queues.is_shutdown:
        state.release_unviewed_stopped_transcripts()


def _open_chat_stream(
    state: ChatAppState, chat_id: str, build_feed: Callable[[], object]
) -> "queue.Queue[dict[str, Any] | None]":
    """Register a stream of the chat, then build the reader that feeds it.

    Registered first because the release of stopped chats spares only a chat with an open
    stream: a feed built before the registration could be released by an observe event in
    between, leaving the stream with nothing feeding it. A build that raises unregisters the
    stream, which would otherwise keep the chat resident for good.
    """
    event_queue = state.event_queues.register(chat_id)
    is_fed = False
    try:
        build_feed()
        is_fed = True
    finally:
        if not is_fed:
            state.event_queues.unregister(chat_id, event_queue)
    return event_queue


def _stream_events(chat_id: str) -> Response:
    """SSE stream for a chat's new events.

    Keyed by chat, so the stream follows the chat through a handoff: the successor's events
    and the switch chip arrive on the same connection as the retiring agent's did.
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)

    state = get_state()
    event_queue = _open_chat_stream(state, chat_id, lambda: state.get_or_create_watcher(agent_info))

    return _sse_response(state, chat_id, event_queue, state.is_main_session_event)


# A NOT_READY send's revive retries. ``start_agent_for_send`` waits for codex's daemon only when it
# starts the agent; for one that already reads as running it returns at once, so the daemon may
# still be coming up when the retries begin.
_REVIVE_RETRY_INTERVAL_SECONDS: Final[float] = 0.5


_REVIVE_RETRY_BUDGET_SECONDS: Final[float] = 15.0


def _revive_and_retry_send(
    agent_info: AgentInfo,
    agent_manager: AgentManager,
    session: AgentHarnessSession,
    send_message_request: SendMessageRequest,
    message_id: str,
    sleep: Callable[[float], None] = time.sleep,
    budget_seconds: float = _REVIVE_RETRY_BUDGET_SECONDS,
) -> SendOutcome:
    """Start a not-ready agent and retry the send, giving every harness the revive invariant.

    The file-session harnesses auto-start a STOPPED agent inside mngr's own send
    (``is_start_desired``) -- "sending the agent a message revives it". A live-connection
    harness (codex) instead reports NOT_READY when its daemon is unreachable, so this
    supplies the same behavior at the endpoint: start the agent the way ``mngr message`` does
    before it delivers (``start_agent_for_send``: a relaunch for an agent whose process exited
    in its session, a no-op when it is already running), then retry while the agent comes up.
    Returns the final outcome -- a daemon still unreachable at the deadline keeps the honest
    NOT_READY -> 503, a send Stop took back meanwhile is WITHDRAWN, and a ``SendFailedError``
    from a retry propagates to the caller's handler like a first-attempt one. A start that fails
    raises ``AgentStartFailedError``: nothing is starting, so it is not "not ready".
    """
    try:
        start_agent_for_send(agent_info.name)
    except MngrError as e:
        logger.warning("Could not revive agent {} for a send: {}", agent_info.name, e)
        raise AgentStartFailedError(agent_info.name, e) from e
    # The observe stream will not see the revival for minutes (no pid to watch while the
    # agent was stopped); reflect it now so the UI's liveness unblocks with the send.
    agent_manager.note_agent_alive(agent_info.id)
    deadline = time.monotonic() + budget_seconds
    outcome = SendOutcome.NOT_READY
    while outcome is SendOutcome.NOT_READY and time.monotonic() < deadline:
        sleep(_REVIVE_RETRY_INTERVAL_SECONDS)
        if not agent_manager.claim_send_for_delivery(agent_info.id, message_id):
            return SendOutcome.WITHDRAWN
        outcome = session.send(send_message_request.message, message_id, not send_message_request.is_single_send)
    return outcome


# How long a send waits for a starting agent before handing the message to mngr anyway, whose own
# send waits for the harness too (just without a way for Stop to take the message back).
_CONNECT_WAIT_BUDGET_SECONDS: Final[float] = 15.0


def _wait_until_agent_accepts_input(
    agent_info: AgentInfo,
    agent_manager: AgentManager,
    session: AgentHarnessSession,
    message_id: str,
    sleep: Callable[[float], None] = time.sleep,
    budget_seconds: float = _CONNECT_WAIT_BUDGET_SECONDS,
) -> None:
    """Bring a stopped or starting agent up before its message is handed over, or until Stop takes it back.

    Waiting here rather than inside mngr's send is what lets Stop withdraw the message: until the
    harness accepts input nothing has reached the agent. Only a harness with a ready marker is
    waited for here. One without (codex) is waited for by its start, which returns once its daemon
    takes connections; a codex send that still finds the daemon unreachable reports NOT_READY at
    once, and its revive retries are where Stop reaches it. A start that fails is left to the send,
    which reports the failure the way it always has.
    """
    if is_lifecycle_dead(agent_info.state):
        try:
            start_agent_for_send(agent_info.name)
        except MngrError as e:
            logger.warning("Could not start agent {} ahead of a send: {}", agent_info.name, e)
            return
        agent_manager.note_agent_alive(agent_info.id)
    if get_harness_spec(agent_info.harness).startup_ready_marker is None:
        return
    deadline = time.monotonic() + budget_seconds
    while session.is_starting_up() and not agent_manager.is_send_withdrawn(message_id) and time.monotonic() < deadline:
        sleep(_REVIVE_RETRY_INTERVAL_SECONDS)


# What a composer ``/compact`` is refused with before the agent has an exchange to compact.
NOTHING_TO_COMPACT_DETAIL: Final[str] = "Nothing to compact yet."
NOTHING_TO_COMPACT_SEND_FAILURE_KIND: Final[str] = "nothing_to_compact"
COMPACT_WHILE_STOPPED_DETAIL: Final[str] = "The agent isn't running. Send it a message to start it, then /compact."
# The message route's status for a /compact the chat asked mngr to run instead of sending it, which
# no transcript turn will echo.
COMPACTION_REQUESTED_SEND_STATUS: Final[str] = "compaction_requested"
# The message route's status for a send Stop took back before it landed: nothing reached the agent.
WITHDRAWN_SEND_STATUS: Final[str] = "withdrawn"
# The message route's status for a send delivered by a second send, mngr having been unable to confirm the
# first, which may have landed too.
RESENT_SEND_STATUS: Final[str] = "resent"
# The refusals that are the chat's own decision not to send, answered 409 rather than as a failure.
_DECLINED_SEND_FAILURE_KINDS: Final[frozenset[str]] = frozenset(
    {NOTHING_TO_COMPACT_SEND_FAILURE_KIND, COMPACT_UNAVAILABLE_SEND_FAILURE_KIND}
)


@pure
def _has_compactable_exchange(events: list[dict[str, Any]]) -> bool:
    """Whether a transcript holds a user turn and an assistant reply, the least Claude Code agrees to compact.

    Claude Code refuses a smaller one ("Not enough messages to compact.") only after its
    ``PreCompact`` hook has fired, and no ``PostCompact`` follows to clear the status that hook set.
    """
    return any(is_genuine_user_turn(event) for event in events) and any(
        event.get("type") == "assistant_message" for event in events
    )


@pure
def _events_since_last_compaction(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events after the transcript's last compacted event, or all of them when it has none."""
    last_compaction_index = max(
        (index for index, event in enumerate(events) if is_context_compacted_event(event)), default=-1
    )
    return events[last_compaction_index + 1 :]


def _composer_compact_handling_of(agent_info: AgentInfo, text: str) -> ComposerCompactHandling:
    """What the chat does with ``text``: what the agent's harness does with a ``/compact``, else send it as text."""
    if not is_compact_command(text):
        return ComposerCompactHandling.SENT_AS_TEXT
    return get_harness_spec(agent_info.harness).composer_compact_handling


def _request_compaction_from_mngr(
    agent_manager: AgentManager, agent_info: AgentInfo, text: str, events: list[dict[str, Any]]
) -> SendOutcome:
    """Have mngr compact the agent in place of sending a composer ``/compact``, and show the compaction as requested.

    Declined with ``SendFailedError`` when nothing was said since the last compaction, and while
    the agent is stopped or busy: mngr's compaction would abort a running turn.
    """
    if not _has_compactable_exchange(_events_since_last_compaction(events)):
        raise SendFailedError(NOTHING_TO_COMPACT_DETAIL, NOTHING_TO_COMPACT_SEND_FAILURE_KIND)
    if is_lifecycle_dead(agent_info.state):
        raise SendFailedError(COMPACT_WHILE_STOPPED_DETAIL, COMPACT_UNAVAILABLE_SEND_FAILURE_KIND)
    agent_state = agent_manager.get_agent_by_id(agent_info.id)
    if agent_state is not None and (
        agent_state.activity_state not in (None, ActivityState.IDLE) or agent_state.queued_messages
    ):
        raise SendFailedError(COMPACT_WHILE_BUSY_DETAIL, COMPACT_UNAVAILABLE_SEND_FAILURE_KIND)
    requested_at = time.monotonic()
    agent_manager.request_agent_compaction(AgentId(agent_info.id), compact_command_instructions(text))
    agent_manager.note_compaction_requested(agent_info.id, CompactionCause.MANUAL, requested_at)
    return SendOutcome.OK


def _deliver_message(
    state: ChatAppState, agent_info: AgentInfo, text: str, message_id: str, is_resent_when_unsure: bool = True
) -> SendOutcome:
    """Deliver one message to an agent the way the message route does, revival included.

    A composer ``/compact`` for a harness that cannot take it as text is never sent: mngr is asked
    to compact the agent instead. Raises ``SendFailedError`` with the harness's own words when it
    refused, or with the chat's own reason for a ``/compact`` it declines, and can raise mngr's
    ``AgentNotFoundError`` when mngr no longer lists the agent. Shared with the handoff (its
    summary request and the sends it held), so every message a chat's agent receives takes one
    path.
    """
    # Ensure the watcher exists BEFORE the send, as the tap and stop endpoints already do. For
    # a harness that holds its own queue (antigravity), the watcher owns the only thread that
    # can ever deliver it -- so a send arriving here first (a headless client, or the first
    # request after a restart) would otherwise enqueue a message with nothing running to drain
    # it, and decide "is a turn open?" from an unpublished reading.
    watcher = state.get_or_create_watcher(agent_info)
    agent_manager = state.agent_manager
    compact_handling = _composer_compact_handling_of(agent_info, text)
    match compact_handling:
        case ComposerCompactHandling.REQUESTED_FROM_MNGR:
            return _request_compaction_from_mngr(agent_manager, agent_info, text, watcher.get_all_events())
        case ComposerCompactHandling.FORWARDED_TO_HARNESS:
            if not _has_compactable_exchange(watcher.get_all_events()):
                raise SendFailedError(NOTHING_TO_COMPACT_DETAIL, NOTHING_TO_COMPACT_SEND_FAILURE_KIND)
        case ComposerCompactHandling.SENT_AS_TEXT:
            pass
        case _ as unreachable:
            assert_never(unreachable)

    # The agent's session owns the whole send lifecycle (contract A1/A2): the file session
    # records the message as *Sending* around mngr's blocking delivery (greying the tap button
    # for the duration); the codex session hands it to its live ledger, passing ``message_id``
    # only as the correlation token the committed item echoes back.
    session = agent_manager.get_or_create_session(agent_info)
    # Taken before the send, which can wait out mngr's confirmation window while the compaction
    # it starts is already running.
    requested_at = time.monotonic()
    sent_after = agent_manager.note_send_begun(agent_info.id)
    # A send that has to wait for the agent to come up -- a stopped agent the send starts, or a
    # harness still starting -- reads as Connecting on the chat until it resolves (as waking up,
    # for the stopped agent). A room's send starts nothing (it appends to the room's transcript),
    # so a stopped room stays stopped and reads so (the multiplayer spec, section 11).
    is_revived_by_send = get_harness_spec(agent_info.harness).is_revived_by_send
    with agent_manager.track_connecting_send(agent_info.id, message_id, text) as mark_connecting:
        is_waking_up = is_revived_by_send and is_lifecycle_dead(agent_info.state)
        if is_waking_up or session.is_starting_up():
            mark_connecting(is_waking_up)
            _wait_until_agent_accepts_input(agent_info, agent_manager, session, message_id)
        if not agent_manager.claim_send_for_delivery(agent_info.id, message_id):
            return SendOutcome.WITHDRAWN
        outcome = session.send(text, message_id, is_resent_when_unsure)
        if outcome is SendOutcome.NOT_READY:
            mark_connecting(False)
            outcome = _revive_and_retry_send(
                agent_info,
                agent_manager,
                session,
                SendMessageRequest(message=text, message_id=message_id, is_single_send=not is_resent_when_unsure),
                message_id,
            )
        if outcome is SendOutcome.RESENT:
            agent_manager.note_resent_send(agent_info.id, text, sent_after)
        # A delivered send means the agent is up: mngr's own send auto-starts a stopped
        # file-harness agent (``is_start_desired``), and the observe stream would not see that
        # revival for minutes. Reflect it now, as the codex revive above does, so the UI's
        # liveness unblocks with the send and a handoff's summary wait and stop step read a
        # lifecycle that is true rather than one that says the agent they just messaged is dead.
        # Inside the connecting scope, so the chat never reads as stopped and not connecting,
        # which would let the stopped-chat release drop the watcher of the chat it revived.
        if outcome.is_delivered and is_revived_by_send:
            agent_manager.note_agent_alive(agent_info.id)
        if outcome.is_delivered:
            agent_manager.clear_interrupted(agent_info.id)
    if outcome.is_delivered and compact_handling is ComposerCompactHandling.FORWARDED_TO_HARNESS:
        agent_manager.note_compaction_requested(agent_info.id, CompactionCause.MANUAL, requested_at)
    return outcome


class _ServerSecretRequestBridge(SecretRequestChatBridge):
    """The router's side of the secret-request routes: chats resolved, and notices sent through the ordinary send path."""

    def lookup_chat(self, chat_id: str) -> ChatLookup:
        if not get_state().agent_manager.is_agent_list_known():
            return ChatLookup.NOT_READY
        if _find_active_agent(chat_id) is None:
            return ChatLookup.UNKNOWN
        return ChatLookup.KNOWN

    def deliver_notice(self, chat_id: str, text: str) -> None:
        message_id = uuid4().hex
        accepted = _send_to_chat(
            get_state(),
            ChatId(chat_id),
            SendMessageRequest(message=text, message_id=message_id),
            message_id,
            # The notice answers a request the agent itself filed, so it reaches the agent whatever
            # account it runs on.
            is_refused_on_signed_out_account=False,
            delivered_text=text,
            is_sent_by_owner=None,
        )
        if isinstance(accepted, _SendRefused):
            raise NoticeDeliveryError(accepted.answer.detail)


class _ServerCloudConnectionsBridge(CloudConnectionsChatBridge):
    """The router's side of the cloud-connection routes: the chat's agent, its restart, and sends through the ordinary send path."""

    def find_agent(self, chat_id: str) -> AgentInfo | None:
        return _find_active_agent(chat_id)

    def refuse_restart(self, chat_id: str, agent_info: AgentInfo) -> Response | None:
        return _refuse_queue_action_on_primary(agent_info, "restart")

    def restarting(self, chat_id: str, work: Callable[[AgentInfo, Callable[[], str]], Response]) -> Response:
        return _restart_chat_agent(
            chat_id, lambda agent_info: work(agent_info, lambda: _restart_draining_queue(agent_info))
        )

    def send(self, chat_id: str, text: str) -> None:
        message_id = uuid4().hex
        accepted = _send_to_chat(
            get_state(),
            ChatId(chat_id),
            SendMessageRequest(message=text, message_id=message_id),
            message_id,
            # What is sent answers the agent's own permission request, or was already queued for it.
            is_refused_on_signed_out_account=False,
            delivered_text=text,
            is_sent_by_owner=None,
        )
        if isinstance(accepted, _SendRefused):
            raise ChatSendRefusedError(accepted.answer.detail)


def _restart_draining_queue(agent_info: AgentInfo) -> str:
    """Restart the agent by its id and return the messages that were queued for it."""
    watcher, restart_process, settle_activity = _interrupt_capabilities(agent_info)
    with get_state().agent_manager.letting_go_of_unrecorded_sends(agent_info.id):
        return restart_drain(agent_info, watcher, restart_process, settle_activity)


def _build_handoff_capabilities(state: ChatAppState) -> HandoffCapabilities:
    """What the manager's handoffs borrow from the app state and these routes."""
    return HandoffCapabilities(
        ensure_watcher=state.get_or_create_watcher,
        drain_to_composer=lambda agent_info: state.drain_to_composer(
            agent_info, lambda: _restart_agent_process(agent_info.id)
        ),
        deliver=lambda agent_info, text, message_id: _deliver_message(state, agent_info, text, message_id),
    )


class _SendRefused(FrozenModel):
    """A send the chat could not take: the answer the route gives for it, and under which status."""

    answer: ErrorResponse = Field(description="The refusal, a send failure with its kind where the harness said why")
    status: int = Field(description="The HTTP status the route answers it under")


class _SendAccepted(FrozenModel):
    """A send the chat took: handed to its agent, or held (with the handoff phase) while the chat converges."""

    held_phase: HandoffPhase | None = Field(description="The phase the send was held in; None when it was delivered")
    is_compaction_requested: bool = Field(
        default=False, description="Whether the send was a /compact the chat asked mngr to run in its place"
    )
    is_withdrawn: bool = Field(
        default=False, description="Whether Stop took the send back before it landed, so nothing was delivered"
    )
    is_resent: bool = Field(
        default=False,
        description="Whether it was delivered by a second send, mngr having been unable to confirm the first",
    )


def _consider_naming_chat(state: ChatAppState, chat_id: ChatId, message: str) -> None:
    """Hand a message the user sent to a chat to the namer, which names a chat still called "Chat N" from it: the
    words alone, since the note a dictated message carries is addressed to the chat's own model."""
    if state.chat_namer is not None:
        state.chat_namer.consider_message(chat_id, without_dictation_notes(message))


def _advance_first_run_tree(
    state: ChatAppState, chat_id: ChatId, message: str, client_id: str, is_owner: bool
) -> None:
    """Move a first-run chat's first conversation on by a message its user sent that the chat took, delivered or
    held for its agent (``first_run_tree.py``): the words alone, as the namer reads them. A send the chat refused
    moves nothing, since the user sends it again. A message that picked one of the conversation's suggestions is
    reported to the shell, by the suggestion's id, with the client it came from and whether its sender is the
    owner; a secondary chat (a preview) reports nothing."""
    picked = state.agent_manager.advance_first_run_tree(chat_id, without_dictation_notes(message))
    if picked is not None and not state.is_secondary:
        report_first_chat_suggestion(state.shell, picked, client_id, is_owner)


# The send-failure kind a chat whose account was signed out answers with. The composer already
# offers "Choose a provider" in place of the input from the account list, so only a page whose
# list has not caught up with the sign-out sends and meets this.
ACCOUNT_SIGNED_OUT_SEND_FAILURE_KIND: Final[str] = "account_signed_out"

# What a refused send says for each of mngr's kinds and the chat app's ``agent_start_failed``, in place of mngr's
# reason, which is written for its own command line and goes behind the page's details. An unclassified refusal
# (``unknown``) has no sentence of its own, and an unconfirmed one is worded by the page, which offers Send again.
_SEND_FAILURE_SENTENCES: Final[dict[str, str]] = {
    SendFailureKind.INPUT_BLOCKED: "The agent is waiting on something in its terminal. Answer it there.",
    SendFailureKind.AGENT_UNREACHABLE: "The agent isn't running and didn't start.",
    SendFailureKind.NOT_READY: "The agent isn't ready for messages yet.",
    SendFailureKind.STATE_UNKNOWN: "Couldn't reach the agent just now.",
    SendFailureKind.AGENT_NOT_FOUND: "Couldn't find the agent.",
    SendFailureKind.NOT_SUBMITTED: "The agent didn't take your message.",
    AGENT_START_FAILED_SEND_FAILURE_KIND: "This chat's agent couldn't be started.",
}


# The refused sends that are the chat working as it should, which their sentences fully explain: a /compact the chat
# declines, an agent waiting on an answer in its terminal, and one still starting.
_ROUTINE_SEND_FAILURE_KINDS: Final[frozenset[str]] = _DECLINED_SEND_FAILURE_KINDS | frozenset(
    {SendFailureKind.INPUT_BLOCKED.value, SendFailureKind.NOT_READY.value}
)


def _send_failure_sentence(send_failure: SendFailedError) -> str | None:
    """The sentence a refused send shows; a declined /compact's reason is already the chat's sentence for people."""
    if send_failure.kind in _DECLINED_SEND_FAILURE_KINDS:
        return send_failure.detail
    return _SEND_FAILURE_SENTENCES.get(send_failure.kind)


# The kind of a create refused because nothing is signed in: the caller opens the chat awaiting its first send, whose
# page asks for a provider, rather than showing the refusal. A create naming a signed-out account answers
# ``ACCOUNT_SIGNED_OUT_SEND_FAILURE_KIND``, like a send to a chat on one.
NO_PROVIDER_ACCOUNT_CREATE_REFUSAL_KIND: Final[str] = "no_provider_account"
# A rename refused because another chat has the name (or one that differs only in case or punctuation).
NAME_TAKEN_RENAME_REFUSAL_KIND: Final[str] = "name_taken"


def _is_account_signed_out(agent_info: AgentInfo) -> bool:
    """Whether the agent's ``account`` label names an account no longer signed in (a chat from before accounts has
    none, and a room runs on none whatever its labels say).

    An index that cannot be read says nothing about this account, so the send goes through.
    """
    account_id = account_id_of(agent_info.harness, agent_info.labels)
    if account_id is None:
        return False
    try:
        return not account_exists(account_id)
    except AccountError as e:
        logger.warning("Could not check whether account {} is still signed in: {}", account_id, e)
        return False


def _send_to_chat(
    state: ChatAppState,
    chat_id: ChatId,
    send_message_request: SendMessageRequest,
    message_id: str,
    # A chat whose account was signed out takes no more of the user's messages until it moves to
    # another provider: its agent still holds the credential it loaded, and would keep using it.
    is_refused_on_signed_out_account: bool,
    # What the agent is handed: the request's words, prefixed with the author for a sender other than the owner
    # (``_attribution_for_chat``). The stamp, the activity report, and the naming read the words alone.
    delivered_text: str,
    # Whether the sender is the workspace's owner, for the activity report; None for a send no person's page made.
    is_sent_by_owner: bool | None,
) -> _SendAccepted | _SendRefused:
    """The ordinary send path, shared by the message route, the intake, and the secret-request notice: hold the send
    while the chat converges, else deliver it to the active agent; either way record the client's activity and the
    chat's last message. A send that could not be taken is the refusal the caller answers or logs."""
    agent_manager: AgentManager = state.agent_manager
    # The late answer to a request a previous recurrence left pending reaches no agent; its sender is told it was
    # delivered, so it stops repeating it.
    if agent_manager.drop_late_answer(chat_id, delivered_text):
        return _SendAccepted(held_phase=None)
    # While the chat converges on a new agent every send is held for it (spec 5.7): accepted,
    # persisted on the record, and delivered in order once the successor runs.
    held_phase = agent_manager.hold_send(chat_id, message_id, delivered_text, _held_send_origin(send_message_request))
    is_compaction_requested = False
    is_resent = False
    if held_phase is None:
        # Resolved after the hold said the chat is not converging: a handoff that finished between
        # the caller's lookup and the hold would leave that lookup naming the retiring agent, which
        # is archived by then and must receive nothing.
        agent_info = _find_active_agent(str(chat_id))
        if agent_info is None:
            return _SendRefused(answer=_send_to_gone_chat_error(str(chat_id)), status=404)
        if is_refused_on_signed_out_account and _is_account_signed_out(agent_info):
            detail = "You signed out of the account this chat runs on. Choose a provider to continue it on."
            return _SendRefused(
                answer=SendFailureResponse(
                    detail=detail, kind=ACCOUNT_SIGNED_OUT_SEND_FAILURE_KIND, user_facing_message=detail, routine=True
                ),
                status=409,
            )
        try:
            # A seeded chat whose agent was launched as the user signed in has its conversation to deliver
            # ahead of the first words sent to it; the seed counts as delivered only with a send that went
            # through.
            is_resent_when_unsure = not send_message_request.is_single_send
            outcome = agent_manager.carry_pending_seed(
                chat_id,
                agent_info.harness,
                delivered_text,
                lambda text: _deliver_message(state, agent_info, text, message_id, is_resent_when_unsure),
            )
        except AgentNotFoundError as e:
            # Destroyed while the send was in flight: the chat is gone, not refusing.
            logger.info("Agent {} was destroyed while a message to it was in flight: {}", agent_info.name, e)
            return _SendRefused(answer=_send_to_gone_chat_error(str(chat_id)), status=404)
        except SendFailedError as send_failure:
            # The sentence comes from here, the only side that knows which case it met; the page picks what to offer
            # by the kind. A /compact the chat declines is a refusal, not a failure.
            logger.info("Send to chat {} failed: {}", chat_id, send_failure.kind)
            is_declined = send_failure.kind in _DECLINED_SEND_FAILURE_KINDS
            status_code = 409 if is_declined else 500
            return _SendRefused(
                answer=refusal_answer(
                    send_failure.detail,
                    user_facing_message=_send_failure_sentence(send_failure),
                    kind=send_failure.kind,
                    is_routine=send_failure.kind in _ROUTINE_SEND_FAILURE_KINDS,
                ),
                status=status_code,
            )
        if outcome is SendOutcome.WITHDRAWN:
            return _SendAccepted(held_phase=None, is_withdrawn=True)
        if outcome is SendOutcome.NOT_READY:
            return _SendRefused(
                answer=refusal_answer(
                    f"Agent '{agent_info.name}' is not ready to receive messages yet (its daemon is starting).",
                    user_facing_message="This chat is still waking up.",
                    kind=str(SendFailureKind.NOT_READY),
                    is_routine=True,
                ),
                status=503,
            )
        if outcome is SendOutcome.FAILED:
            return _SendRefused(
                answer=refusal_answer(
                    f"Failed to send message to agent '{agent_info.name}' (0 successful agents)",
                    user_facing_message=("Your message wasn't delivered. Your text is back in the box."),
                ),
                status=500,
            )
        is_compaction_requested = (
            _composer_compact_handling_of(agent_info, send_message_request.message)
            is ComposerCompactHandling.REQUESTED_FROM_MNGR
        )
        is_resent = outcome is SendOutcome.RESENT
        _report_unreported_runner_ends(state, chat_id)
    record_client_message_activity(state.shell, chat_id, send_message_request, state.is_secondary, is_sent_by_owner)
    # Recorded after the delivery, once the revived process (if any) is up and its pid can be
    # found.
    agent_manager.record_message_sent(chat_id)
    return _SendAccepted(held_phase=held_phase, is_compaction_requested=is_compaction_requested, is_resent=is_resent)


def _report_unreported_runner_ends(state: ChatAppState, chat_id: ChatId) -> None:
    """After a message reaches a chat, tell its agent which of its ``run_in_background.py`` commands will never report.

    A runner stopped before it reported (Imbue Studio ending a chat's commands, a restart) leaves its marker behind
    and its agent waiting on a report that will not come. The notice follows the message rather than preceding it, on
    a thread of its own so the send it follows is not held up.
    """
    ended = state.agent_manager.claim_unreported_runner_ends(chat_id)
    if not ended:
        return
    threading.Thread(
        target=_deliver_unreported_runner_ends_notice,
        args=(current_app.app_context(), state, chat_id, unreported_runner_ends_notice(ended)),
        daemon=True,
        name="unreported-runner-ends",
    ).start()


def _deliver_unreported_runner_ends_notice(
    app_context: AppContext, state: ChatAppState, chat_id: ChatId, notice: str
) -> None:
    """Send the notice under the app's context, which the send path resolves the agent through."""
    message_id = uuid4().hex
    with app_context:
        accepted = _send_to_chat(
            state,
            chat_id,
            SendMessageRequest(message=notice, message_id=message_id),
            message_id,
            # The commands were the agent's own, so it hears of them whatever account it runs on.
            is_refused_on_signed_out_account=False,
            delivered_text=notice,
            is_sent_by_owner=None,
        )
    if isinstance(accepted, _SendRefused):
        logger.warning(
            "Could not tell chat {} of its unreported background commands: {}", chat_id, accepted.answer.detail
        )


def _is_chat_being_created(agent_manager: AgentManager, chat_id: ChatId) -> bool:
    provisional = agent_manager.get_provisional_chat(str(chat_id))
    return provisional is not None and provisional.phase is ProvisionalChatPhase.CREATING


def _hold_send_for_chat_being_created(
    state: ChatAppState,
    chat_id: ChatId,
    send_message_request: SendMessageRequest,
    delivered_text: str,
    message_id: str,
    identity: RequestIdentity,
) -> bool:
    """Hold a send to a chat whose create is still running, as a send the chat took; False when the chat is not
    being created. The chat app keeps it until the agent lands, so a page closed meanwhile loses nothing. The
    held text is the attributed one, so the agent the chat gets still learns a non-owner's author."""
    is_held = state.agent_manager.hold_send_for_chat_being_created(
        chat_id, message_id, delivered_text, _held_send_origin(send_message_request)
    )
    if not is_held:
        return False
    _consider_naming_chat(state, chat_id, send_message_request.message)
    record_client_message_activity(
        state.shell, chat_id, send_message_request, state.is_secondary, is_owner_participant(identity)
    )
    _advance_first_run_tree(
        state, chat_id, send_message_request.message, send_message_request.client_id, is_owner_participant(identity)
    )
    _act_on_accepted_send(state, chat_id, message_id, send_message_request.message, identity)
    return True


class _AttributedSend(FrozenModel):
    """A send as the agent is handed it, and the annotation that records who sent it (None for a sender no proxy
    vouched for, whose words read as the owner's)."""

    delivered_text: str = Field(description="The words, prefixed with the author when the harness reads one")
    annotation: AuthorAnnotation | None = Field(description="The chat's record of the sender, written before delivery")
    told_of_removals_at: float | None = Field(
        description="When the memories the user removed were read for this send (epoch seconds): once the chat takes "
        "it, its agent has heard of every removal up to then. None for a send that can carry no note of them"
    )


class _RemovalsToTell(FrozenModel):
    """The memories the user removed that a person's message is to tell its chat's agent of."""

    removed: tuple[RemovedNote, ...] = Field(description="The removals the chat has not heard of, newest first")
    read_at: float = Field(description="When the removals were read, epoch seconds")


def _attributed_send(
    state: ChatAppState,
    message: str,
    message_id: str,
    identity: RequestIdentity,
    is_prefixed: bool,
    removals: _RemovalsToTell | None,
) -> _AttributedSend:
    """The text the agent is handed for the sender ``identity`` vouches for (the multiplayer spec, sections 5.1 and
    5.3): the words as they are for the owner (under either key) and for a slash command or bash input, else prefixed
    ``[from: <name>] `` when the harness the words are for reads a prefix (``is_prefixed``; a room records the
    author from the annotation alone); every sender a proxy vouched for gets an annotation (the owner's never
    prefixed, and a request with no header -- a script's, the terminal's -- never annotated, so the annotations say
    who actually wrote here). The identity is read from the request by the caller, since an intake's send may run
    off the request thread.

    For an agent (not a room), the request for help building an app goes behind the block that asks for its
    scripted reply (``build_app_request.py``), after any prefix, since the page reads the words behind the prefix;
    the note naming the memories the user removed (``removals``, ``removed_memories.py``) goes between the two. The
    annotation hashes the text as delivered, which is what the transcript records."""
    sender = participant_key_of(identity)
    display_name = prefix_safe_name(state.roster.display_name_of(sender, identity), sender)
    words = with_build_app_request_block(message) if is_prefixed else message
    told_of_removals_at = None
    if removals is not None:
        words = with_removed_memories_block(words, removals.removed)
        told_of_removals_at = removals.read_at
    if is_owner_participant(identity):
        annotation = (
            new_author_annotation(message_id, sender, display_name, words) if identity.is_header_present else None
        )
        return _AttributedSend(delivered_text=words, annotation=annotation, told_of_removals_at=told_of_removals_at)
    delivered = author_prefix(display_name) + words if is_prefixed and not is_unprefixable_input(message) else words
    return _AttributedSend(
        delivered_text=delivered,
        annotation=new_author_annotation(message_id, sender, display_name, delivered),
        told_of_removals_at=told_of_removals_at,
    )


def _attribution_for_chat(
    state: ChatAppState, chat_id: ChatId, message: str, message_id: str, identity: RequestIdentity
) -> _AttributedSend:
    """The text the agent is handed for a send to an existing chat, and its annotation, for the harness the chat's
    state says the words are for; nothing is recorded yet."""
    is_prefixed = _is_author_prefixed(state, chat_id, None)
    removals = _removals_to_tell(state, chat_id, message, identity) if is_prefixed else None
    return _attributed_send(state, message, message_id, identity, is_prefixed, removals)


def _removals_to_tell(
    state: ChatAppState, chat_id: ChatId, message: str, identity: RequestIdentity
) -> _RemovalsToTell | None:
    """The memories the user removed since the chat's agent last heard of them, which a person's message to it
    carries, counted from the chat's stamp; none for a chat this app never created an agent for nor messaged. None
    for a send no proxy stamped (no person's), for a slash command or bash input, and in a preview, whose memory
    folder is read-only and whose chats the live chat app tells."""
    if not identity.is_header_present or is_unprefixable_input(message) or state.memory_folder.is_read_only:
        return None
    # Read before the removals, so one made meanwhile is told again rather than never.
    read_at = time.time()
    heard_since = state.agent_manager.removals_heard_since(chat_id)
    if heard_since is None:
        return _RemovalsToTell(removed=(), read_at=read_at)
    try:
        removed = state.memory_folder.removed_since(datetime.fromtimestamp(heard_since, timezone.utc))
    except OSError as e:
        logger.opt(exception=e).warning("Could not read the removed memories to tell chat {} of", chat_id)
        return None
    return _RemovalsToTell(removed=removed, read_at=read_at)


def _recorded_delivery(state: ChatAppState, chat_id: ChatId, attributed: _AttributedSend) -> str:
    """The text the agent is handed, its annotation recorded before delivery."""
    if attributed.annotation is not None:
        state.authors.record(chat_id, attributed.annotation)
    return attributed.delivered_text


def _note_told_of_removals(state: ChatAppState, chat_id: ChatId, attributed: _AttributedSend) -> None:
    """Once the chat took a person's message, or holds it for the agent it will deliver it to, its agent has heard
    of every removal read for it."""
    if attributed.told_of_removals_at is not None:
        state.agent_manager.record_told_of_removals(chat_id, attributed.told_of_removals_at)


def _is_author_prefixed(state: ChatAppState, chat_id: ChatId, target_kind: ChatKind | None) -> bool:
    """Whether the harness the text is for learns a non-owner's author from the delivered text's prefix: the
    switch's target while one is in flight (or named by the caller), the room being created for a chat with no
    agent yet, else the active agent's; a room records the author from the annotation instead. A chat the app
    knows nothing of reads as prefixed, like the agent it will get."""
    if target_kind is not None:
        return target_kind is not ChatKind.ROOM
    handoff = state.agent_manager.get_handoff_state(chat_id)
    if handoff is not None:
        return get_harness_spec(handoff.target_harness).is_author_prefixed
    provisional = state.agent_manager.get_provisional_chat(str(chat_id))
    if provisional is not None:
        return provisional.kind is not ChatKind.ROOM
    agent_info = _find_active_agent(str(chat_id))
    return agent_info is None or get_harness_spec(agent_info.harness).is_author_prefixed


def _act_on_accepted_send(
    state: ChatAppState, chat_id: ChatId, message_id: str, text: str, identity: RequestIdentity
) -> None:
    """What a person's or a visiting agent's send does once it was accepted (the multiplayer spec, sections 6.5 and
    7.4): it is posted to the tray, hopping their entry and naming the people a room message mentions, whose clients
    raise it as a bubble; and in a room the mentions act, people marked and the agent or a chat sent the message. In an
    agent chat a handle is a word the agent reads like any other. A send no proxy stamped (a script's, the
    terminal's) is nobody's speech: it raises no bubble and its mentions act on nothing. Takes the sender's
    ``identity`` rather than reading the request's, since an intake nobody waits on and a room's first message land
    on threads of their own."""
    if not identity.is_header_present:
        return
    snapshot = state.agent_manager.get_chat_snapshot(str(chat_id))
    if snapshot is None:
        return
    handler = state.mention_handler
    targets: tuple[MentionTarget, ...] = ()
    if snapshot.kind is ChatKind.ROOM and handler is not None:
        targets = handler.resolve(text)
    sender = participant_key_of(identity)
    if state.tray_feed is not None:
        state.tray_feed.post_bubble(
            sender, chat_id, snapshot.title, text, message_id, mentioned_people(targets), BubbleKind.MESSAGE
        )
    if handler is not None and targets:
        sender_name = prefix_safe_name(state.roster.display_name_of(sender, identity), sender)
        handler.act(targets, chat_id, snapshot.title, message_id, text, sender, sender_name)


def _me_endpoint() -> Response:
    """``GET /api/me``: the requester's participant key, which the page tells its own turns by."""
    return model_response(MeResponse(participant=request_participant()))


# Where this app serves a participant's picture from its own origin: the roster names every picture on the shell's
# (a person's from its own picture route, the workspace agent's from the avatar's icon), which the page cannot fetch.
PARTICIPANT_PICTURE_ROUTE: Final[str] = "/api/participants/<key>/picture"
_PICTURE_TIMEOUT_SECONDS: Final[float] = 5.0
# What the shell's picture answer says beyond its type, relayed as it is: its caching, and the image hardening the
# shell sends with every image (not sniffed into another type; an svg runs nothing on a direct visit).
_RELAYED_PICTURE_HEADERS: Final[tuple[str, ...]] = (
    "Cache-Control",
    "X-Content-Type-Options",
    "Content-Security-Policy",
)


@pure
def _participant_picture_path(key: ParticipantKey, shell_picture_url: str) -> str:
    """This app's picture path for a participant, carrying the shell URL's query (its version, or the icon's size)
    so a page's cache follows the picture."""
    query = shell_picture_url.partition("?")[2]
    return f"/api/participants/{key}/picture" + (f"?{query}" if query else "")


def _participants_endpoint() -> Response:
    """``GET /api/participants``: the roster as the shell holds it, every picture the shell serves pointed at this
    origin, since the page cannot fetch the shell's."""
    participants = tuple(
        entry.model_copy_update(
            to_update(
                entry.field_ref().profile_picture_url, _participant_picture_path(entry.key, entry.profile_picture_url)
            )
        )
        if entry.profile_picture_url is not None and entry.profile_picture_url.startswith("/")
        else entry
        for entry in get_state().roster.document().participants
    )
    return model_response(ParticipantsResponse(participants=participants))


def _participant_picture_endpoint(key: str) -> Response:
    """A participant's picture, fetched from the shell over loopback: a person's profile picture as the shell keeps
    it, or the workspace agent's selected avatar icon. The shell is asked at the roster's picture path with the page's
    own query (the version, or the icon's size), so its caching answer is about the address the page asked under."""
    state = get_state()
    try:
        participant_key = ParticipantKey(key)
    except InvalidIdentityValueError:
        return error_response(f"No participant {key!r}", 404)
    entry = state.roster.participant(participant_key)
    if entry is None or entry.profile_picture_url is None or not entry.profile_picture_url.startswith("/"):
        return error_response(f"{key} has no picture here", 404)
    picture_path = entry.profile_picture_url.partition("?")[0]
    # The listing hands out ASCII queries alone (the shell's version, the icon's size): any other names no picture.
    if not request.query_string.isascii():
        return error_response(f"{key} has no picture under that query", 404)
    query = request.query_string.decode()
    try:
        answer = state.http_client.get(
            f"{shell_base_url()}{picture_path}" + (f"?{query}" if query else ""), timeout=_PICTURE_TIMEOUT_SECONDS
        )
    except httpx.HTTPError as e:
        logger.debug("Could not fetch the picture of {} from the shell: {}", key, e)
        return error_response("The picture could not be fetched", 502)
    if not answer.is_success:
        return error_response(f"The shell answered {answer.status_code} for the picture", 502)
    response = Response(answer.content, mimetype=answer.headers.get("Content-Type", "image/png"))
    for name in _RELAYED_PICTURE_HEADERS:
        value = answer.headers.get(name)
        if value is not None:
            response.headers[name] = value
    return response


def _send_message_endpoint(chat_id: str) -> Response:
    """Send a message to a chat: its active agent receives it, or the chat app holds it while the chat converges."""
    state = get_state()
    agent_manager: AgentManager = state.agent_manager
    # Until the first agent list has been read, an unknown id says nothing about the agent, so
    # the answer is "not ready" rather than 404: an in-workspace sender backs off to `mngr
    # message` on a 404 (`system/scripts/message_chat.py`), and a 404 during the seconds after
    # a chat-app boot would route messages around the app instead of waiting for it.
    if not agent_manager.is_agent_list_known():
        return _agent_list_not_known_response()
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return _send_to_gone_chat_response(chat_id)
    send_message_request = parse_request_body(SendMessageRequest)
    if not send_message_request.message_id:
        return _send_message(state, chat_id, parsed, send_message_request, uuid4().hex)
    # A page that got no answer sends the same message again under the same id; the ledger answers
    # the repeat as the first send was answered rather than delivering it twice.
    message_id = send_message_request.message_id
    try:
        return state.send_ledger.send_once(
            f"{chat_id}:{message_id}",
            lambda: _send_message(state, chat_id, parsed, send_message_request, message_id),
            _replay_send_answer,
            send_message_request.is_repeat,
        )
    except SendStillUnderWayError:
        # The first send may still deliver the message, so this one is unconfirmed rather than refused.
        return refusal_response(
            "The message is still on its way.", 503, kind=SendFailureKind.SUBMISSION_UNCONFIRMED.value
        )
    except RepeatedSendOutcomeUnknownError:
        return model_response(
            SendFailureResponse(
                detail="Couldn't confirm your message arrived.", kind=SendFailureKind.SUBMISSION_UNCONFIRMED.value
            ),
            500,
        )


def _replay_send_answer(data: bytes, status: int) -> Response:
    """A send's answer again, for the request that repeated it: held (202), delivered, or the refusal of the send
    it repeats: an ``ErrorResponse``, or a ``SendFailureResponse`` where the refusal carried its kind."""
    if status >= 400:
        body = json.loads(data)
        refusal = SendFailureResponse.model_validate(body) if "kind" in body else ErrorResponse.model_validate(body)
        return model_response(refusal, status)
    if status == 202:
        return model_response(HeldSendResponse.model_validate_json(data), 202)
    return model_response(SendMessageResponse.model_validate_json(data), status)


def _send_message(
    state: ChatAppState, chat_id: str, parsed: ChatId, send_message_request: SendMessageRequest, message_id: str
) -> Response:
    """The message route's send itself, once per send-time id."""
    agent_manager: AgentManager = state.agent_manager
    # Attributed only once the chat is known to be an agent's or one being created: the annotation is a file under
    # the chat's folder, which a send must not leave behind for a chat that is not there (nor write beside the
    # chats' folders for an id that is no chat's, such as ``..``).
    if _find_active_agent(chat_id) is None and not _is_chat_being_created(agent_manager, parsed):
        return _send_to_gone_chat_response(chat_id)
    attributed = _attribution_for_chat(state, parsed, send_message_request.message, message_id, request_identity())
    # A late answer to a request a previous recurrence left pending reaches no chat, so it has no effect on one: no
    # annotation is recorded, and no chat is named from it.
    if agent_manager.drop_late_answer(parsed, attributed.delivered_text):
        return model_response(SendMessageResponse(status="ok"))
    delivered_text = _recorded_delivery(state, parsed, attributed)
    if _find_active_agent(chat_id) is None:
        if _hold_send_for_chat_being_created(
            state, parsed, send_message_request, delivered_text, message_id, request_identity()
        ):
            _note_told_of_removals(state, parsed, attributed)
            return model_response(HeldSendResponse(status="held", phase=None), 202)
        # The create may have landed between the lookup and the hold, which then refuses.
        if _find_active_agent(chat_id) is None:
            return _send_to_gone_chat_response(chat_id)

    # Alongside the delivery rather than after it, which can take seconds: the name should land
    # while the agent is still answering.
    _consider_naming_chat(state, ChatId(chat_id), send_message_request.message)
    accepted = _send_to_chat(
        state,
        ChatId(chat_id),
        send_message_request,
        message_id,
        is_refused_on_signed_out_account=True,
        delivered_text=delivered_text,
        is_sent_by_owner=is_owner_participant(request_identity()),
    )
    if isinstance(accepted, _SendRefused):
        return model_response(accepted.answer, accepted.status)
    if not accepted.is_withdrawn:
        _advance_first_run_tree(
            state,
            ChatId(chat_id),
            send_message_request.message,
            send_message_request.client_id,
            is_owner_participant(request_identity()),
        )
        _note_told_of_removals(state, parsed, attributed)
    _act_on_accepted_send(state, ChatId(chat_id), message_id, send_message_request.message, request_identity())
    # A 202 tells the page to keep its "Sending" placeholder and the script that nothing needs
    # backing off.
    if accepted.held_phase is not None:
        return model_response(HeldSendResponse(status="held", phase=accepted.held_phase), 202)
    if accepted.is_withdrawn:
        status = WITHDRAWN_SEND_STATUS
    elif accepted.is_compaction_requested:
        status = COMPACTION_REQUESTED_SEND_STATUS
    elif accepted.is_resent:
        status = RESENT_SEND_STATUS
    else:
        status = "ok"
    return model_response(SendMessageResponse(status=status))


@pure
def _held_send_origin(send_message_request: SendMessageRequest) -> HeldSendOrigin:
    """Who a send held during a handoff came from: a chat page names its client, anything else is a script."""
    return HeldSendOrigin.CLIENT if is_client_activity_reportable(send_message_request) else HeldSendOrigin.SCRIPT


def _get_harnesses_endpoint() -> Response:
    """The static per-harness model catalogs -- the model bar's compile-time half.

    One response covers every harness (each catalog dumped verbatim, plus the harness's
    spec-level declarations); the frontend keys in by an agent's harness.

    Every harness is always included, deliberately: what the user has signed in to
    decides what they can LAUNCH, not what the app can render. A codex or pi agent that
    exists some other way (``mngr create``, or one left behind after its account was
    removed) still needs its catalog for the model bar to resolve, so narrowing this to
    the signed-in harnesses would strand that agent's chip on an unrecognized model.
    """
    catalogs: dict[str, HarnessCatalogEntry] = {}
    for harness in HARNESS_SPECS:
        # A parsed catalog (pi) reads data files; a bad/absent one must be
        # skipped, not 500 the endpoint for every other harness.
        try:
            catalog = get_catalog(harness).model_dump()
        except (OSError, ValueError) as e:
            logger.warning("Skipping model catalog for harness {}: {}", harness.value, e)
            continue
        # The catalog model is the wire shape for the model bar; the other declarations
        # live on the HarnessSpec and are merged in here so one response carries
        # everything the frontend keys by harness.
        spec = get_harness_spec(harness)
        catalog["popups"] = [popup.model_dump() for popup in spec.popups]
        catalog["supports_compaction"] = spec.supports_compaction
        catalog["can_interrupt_compaction"] = spec.can_interrupt_compaction
        # The harness's user-facing name, from the same table the account labels and the
        # handoff prompt use, so the page names a harness the way the backend does.
        catalog["label"] = HARNESS_LABEL[harness]
        catalogs[harness.value] = HarnessCatalogEntry.model_validate(catalog)
    return model_response(HarnessCatalogsResponse(root=catalogs))


def _agent_switch_options(agent_manager: "AgentManager", agent_info: AgentInfo) -> tuple[ModelOption, ...]:
    """The option set the switch endpoint validates against: per-agent for codex, antigravity and grok, static otherwise.

    Codex has no static catalog, so its valid model/effort/fast set is per-agent -- the ONE reconciled
    set (:meth:`AgentManager.get_codex_model_options`) that the picker offered and the chip matches
    against, seeded on connect and refreshed by each picker-open (D2), falling back to the persisted
    sidecar while that in-memory set is empty (post-restart). Empty (no set and no sidecar) only until
    first populated -- a switch then fails validation, which is correct: nothing to switch to until a
    connect, a picker-open, or a persisted sidecar supplies the account's ``model/list``. Antigravity
    validates against the last list its agent's account fetched from agy. Grok's set is the model list
    its agent's grok caches, with its catalog standing in until there is one. Every other harness
    validates against its static catalog options.
    """
    return agent_manager.get_or_create_session(agent_info).switch_options()


def _set_model_choice_endpoint(chat_id: str) -> Response:
    """Apply a model/effort/fast selection by asking the agent's resolver to switch.

    Harness-blind: it validates the request against the agent's option set (the static catalog for
    claude/pi, the per-agent ``model/list`` set for codex), then hands a concrete identity to the
    resolver's ``switch`` (which decides how to apply it). Returns 400 for an invalid selection, 404
    for an unknown agent, 500 when the switch fails. On success it forces one authoritative
    model-choice broadcast so the frontend reconciles.
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    converging = _refuse_while_converging(chat_id)
    if converging is not None:
        return converging

    req = parse_request_body(SetModelChoiceRequest)
    agent_manager: AgentManager = get_state().agent_manager
    options = _agent_switch_options(agent_manager, agent_info)
    try:
        validate_model_pick(options, req.model_id, req.effort, req.fast)
    except InvalidModelPickError as e:
        return error_response(str(e), 400)

    # The live read is harness-neutral (shared reader), so the resolver -- which owns only
    # the switch/offer side -- is built inline from agent_info rather than cached.
    resolver = build_resolver(agent_info)

    identity = ModelIdentity(model_id=req.model_id, effort=req.effort, fast=req.fast)
    result = resolver.switch(
        identity,
        frozenset(req.axes),
        lambda line: isinstance(agent_manager.send_message_to_agent(AgentId(agent_info.id), line), SendDelivery),
    )
    if not result.ok:
        detail = result.detail or f"Failed to switch model for agent '{agent_info.name}'"
        return error_response(detail, 500)

    # Force one authoritative broadcast so the optimistic pick reconciles even when
    # the resolved value is unchanged (see H1 in the model-bar plan).
    agent_manager.refresh_model_choice(agent_info.id)
    return model_response(SendMessageResponse(status="ok"))


def _get_model_options_endpoint(chat_id: str) -> Response:
    """The models this agent should OFFER in the picker right now.

    Recomputed per request (the frontend calls it each time the picker opens). Two shapes:

    * a DYNAMIC harness (codex, antigravity, grok) returns the FULL per-agent :class:`ModelOption`s
      (``options``) -- id, label, per-model efforts, fast support. Codex has no static catalog and
      fetches them fresh from ``model/list`` on this open (D2), so a subscription-tier change shows up
      live; antigravity answers the last listing its agent's account kept and refreshes it behind, so
      the next open shows the change; grok reads the model list its agent's grok caches, or its
      catalog until there is one.
    * a static/catalog-backed harness (claude, pi) returns ``models`` -- the ids to offer, matched
      back to the static catalog for labels/efforts (``null`` = offer the whole catalog). This
      reflects an account-gated set (pi's authenticated models) on a fresh login without a refetch.
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    resolver = build_resolver(agent_info)
    dynamic_options = resolver.list_offered_options()
    if dynamic_options is not None:
        # Reconcile (D2): this fresh per-open fetch becomes the ONE per-agent set the chip-match and
        # the switch-validation also read, so immediately after this open all three agree. A failed
        # fetch (empty) is NOT stored -- it must not clobber the last-known set (seeded on connect or
        # from an earlier open) that the chip is still matching against. The RAW list behind these
        # mapped options is also written through to the codex sidecar inside the resolver's
        # ``list_offered_options`` (where the raw ``model/list`` is still in hand), so the chip
        # resolves offline after a restart.
        if dynamic_options:
            get_state().agent_manager.get_or_create_session(agent_info).note_offered_options(dynamic_options)
        return model_response(ModelOptionsResponse(options=dynamic_options))
    return model_response(ModelOptionsResponse(models=resolver.list_offered_models()))


def _get_powered_by_endpoint(chat_id: str) -> Response:
    """The agent's credit text -- a per-agent path decoupled from the model bar.

    The text is a pure function of the agent's harness, so it must never blink with the live
    model choice or wait on the catalog fetch. This resolves the harness backend-side and
    returns the harness's verbatim credit string, so the frontend can render it from ``chatId``
    alone, independent of ``model_choice`` and of ``GET /api/harnesses``. A harness that shows
    no credit (claude) declares "", which the frontend renders as nothing. 404 for an unknown
    chat (e.g. a provisional one), which the frontend also treats as "no credit".
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    return model_response(PoweredByResponse(label=get_catalog(agent_info.harness).powered_by_text))


def _get_settings_endpoint() -> Response:
    """``GET /api/settings``: the workspace-wide chat settings."""
    return model_response(ChatSettingsResponse(settings=get_state().chat_settings.read()))


def _known_chat_or_not_found(chat_id: str) -> ChatId | Response:
    """The chat the ref names among the chats this app lists (running, recorded or provisional), else its 404."""
    parsed = parse_chat_ref(chat_id)
    if parsed is None or not get_state().agent_manager.knows_chat(parsed):
        return _chat_not_found_response(chat_id)
    return parsed


def _get_suggestions_endpoint(chat_id: str) -> Response:
    """``GET /api/chats/<chat_id>/suggestions``: the next-step suggestions stored for the chat, with the message
    they follow; ``pending`` while a set for the chat's last reply is being worked out; else ``none``. A page shows
    that set above its composer only while the message is still the chat's last assistant message, so the route
    answers a set left from an earlier turn as it stands. ``sets`` is every set the app remembers for the chat,
    which a page draws under the replies that have been answered."""
    parsed = _known_chat_or_not_found(chat_id)
    if isinstance(parsed, Response):
        return parsed
    state = get_state()
    generator = state.suggestion_generator
    pending_reply_event_id = None if generator is None else generator.get_pending_reply_event_id(parsed)
    # Read before the remembered sets are, since reading the stored set is what remembers it after a start.
    stored = state.agent_manager.get_chat_suggestions(parsed)
    remembered = state.agent_manager.get_remembered_suggestions(parsed)
    if pending_reply_event_id is not None:
        return model_response(ChatSuggestionsResponse.pending(pending_reply_event_id, remembered))
    return model_response(ChatSuggestionsResponse.of(stored, remembered))


def _get_new_chat_suggestions_endpoint() -> Response:
    """``GET /api/suggestions/new-chat?chat_id=<chat-id>``: the things to try in Studio offered to the requester
    on a chat nobody has spoken in, every onboarding item but the tour that is not done, in their fixed order.

    The list is empty when none is offered here at all (``reason_no_new_chat_suggestions`` says why). ``chat_id``
    may be left out, or name a chat this app does not know (one its page has not created yet)."""
    state = get_state()
    chat_ref = request.args.get("chat_id", "")
    # Only an id of a chat's shape can name a folder of this app's, which is where a tree's step is kept.
    chat_id = ChatId(chat_ref) if AGENT_ID_PATTERN.fullmatch(chat_ref) else None
    withheld_reason = reason_no_new_chat_suggestions(
        is_owner=is_owner_participant(request_identity()),
        tour_finished=read_marker(Marker.TOUR_FINISHED),
        is_first_conversation_pending=state.agent_manager.get_first_conversation_state().is_pending,
        tree_step=None if chat_id is None else state.agent_manager.get_first_run_tree_step(chat_id),
        is_switched_on=state.chat_settings.read().is_new_chat_suggestions_enabled,
    )
    if withheld_reason is not None:
        logger.debug("Offering no {} suggestions: {}", SuggestionPlacement.NEW_CHAT.value, withheld_reason)
        return model_response(NewChatSuggestionsResponse(suggestions=()))
    facts = read_new_chat_facts(Path.cwd(), registry_path())
    offered = offered_new_chat_suggestions(facts, datetime.now(timezone.utc))
    return model_response(NewChatSuggestionsResponse(suggestions=offered))


def _get_fast_mode_endpoint(chat_id: str) -> Response:
    """``GET /api/chats/<chat_id>/fast-mode``: the chat's fast mode (off, auto or on, and whether auto has switched)."""
    parsed = _known_chat_or_not_found(chat_id)
    if isinstance(parsed, Response):
        return parsed
    state = get_state().agent_manager.get_fast_mode_state(parsed)
    return model_response(FastModeStateResponse(state=state))


def _put_fast_mode_endpoint(chat_id: str) -> Response:
    """``PUT /api/chats/<chat_id>/fast-mode``: record the chat's fast mode whole; 400 for a body that is not one."""
    parsed = _known_chat_or_not_found(chat_id)
    if isinstance(parsed, Response):
        return parsed
    state = parse_request_body(ChatFastModeState)
    get_state().agent_manager.set_fast_mode_state(parsed, state)
    return model_response(FastModeStateResponse(state=state))


def _get_autocompact_endpoint(chat_id: str) -> Response:
    """``GET /api/chats/<chat_id>/autocompact``: the chat's idle compaction setting (its own, else the workspace default)."""
    parsed = _known_chat_or_not_found(chat_id)
    if isinstance(parsed, Response):
        return parsed
    state = get_state().agent_manager.get_autocompact_state(parsed)
    return model_response(AutocompactStateResponse(state=state))


def _put_autocompact_endpoint(chat_id: str) -> Response:
    """``PUT /api/chats/<chat_id>/autocompact``: record the chat's idle compaction setting whole; 400 for a body that is not one."""
    parsed = _known_chat_or_not_found(chat_id)
    if isinstance(parsed, Response):
        return parsed
    state = parse_request_body(ChatAutocompactState)
    get_state().agent_manager.set_autocompact_state(parsed, state)
    return model_response(AutocompactStateResponse(state=state))


def _put_settings_endpoint() -> Response:
    """``PUT /api/settings``: replace the workspace-wide chat settings whole.

    The body is the settings object; a field left out takes its default, and an out-of-range
    value answers 400.
    """
    settings = parse_request_body(ChatSettings)
    state = get_state()
    state.chat_settings.write(settings)
    state.broadcaster.broadcast_settings_updated()
    return model_response(ChatSettingsResponse(settings=settings))


def _get_suggestion_settings_endpoint() -> Response:
    """``GET /api/settings/suggestions``: the settings, the suggestion switches among them, read at the path
    that changes them.

    The app's manifest names this path as where the workspace's suggestion switches are read and changed
    (``suggestion_settings_path``), which is how the shell's workspace routes find them.
    """
    return model_response(ChatSettingsResponse(settings=get_state().chat_settings.read()))


def _put_suggestion_settings_endpoint() -> Response:
    """``PUT /api/settings/suggestions``: change the suggestion switches the body names and leave every other
    setting as it is; answers the settings as they then stand."""
    update = parse_request_body(SuggestionSettingsUpdate)
    state = get_state()
    settings = state.chat_settings.update(update.apply_to)
    state.broadcaster.broadcast_settings_updated()
    return model_response(ChatSettingsResponse(settings=settings))


def _upload_attachment() -> Response:
    """Store a file the user attached to a chat message under data/uploads/.

    The frontend uploads each attachment here as soon as the user drops, pastes,
    or picks it, then appends the returned absolute path to the message text it
    sends to the agent. Returns the stored path and size so the composer can show
    a preview and reference the file.
    """
    return _store_upload(get_uploads_directory())


def _serve_attachment(relative_path: str) -> Response:
    """Serve a stored attachment for inline preview, confined to data/uploads/."""
    return _serve_upload(get_uploads_directory(), relative_path)


def _delete_attachment(relative_path: str) -> Response:
    """Delete a stored attachment when the user removes it before sending.

    Idempotent: a path that is missing or escapes the uploads directory is a
    no-op, so a double-remove or a stale id still reports success.
    """
    delete_upload(get_uploads_directory(), relative_path)
    return model_response(OkResponse())


def _chat_uploads_directory(chat_id: str) -> Path:
    return get_chat_uploads_directory(get_state().agent_manager.chat_files_root, ChatId(chat_id)).absolute()


def _upload_chat_attachment(chat_id: str) -> Response:
    """Store a file that belongs to one chat (a long paste) in the chat's own folder, which its destroy removes.

    Accepted for any well-formed chat id, a chat awaiting its first send included, as the
    presence route is: the composer stages a paste before that chat's agent exists.
    """
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return _chat_not_found_response(chat_id)
    return _store_upload(_chat_uploads_directory(chat_id))


def _serve_chat_attachment(chat_id: str, relative_path: str) -> Response:
    """Serve one of a chat's own uploads, confined to its folder's uploads directory."""
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return _chat_not_found_response(chat_id)
    return _serve_upload(_chat_uploads_directory(chat_id), relative_path)


def _delete_chat_attachment(chat_id: str, relative_path: str) -> Response:
    """Delete one of a chat's own uploads when the user removes it before sending; idempotent like the plain delete."""
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return _chat_not_found_response(chat_id)
    delete_upload(_chat_uploads_directory(chat_id), relative_path)
    return model_response(OkResponse())


def _store_upload(uploads_directory: Path) -> Response:
    file_storage = request.files.get("file")
    if file_storage is None or not file_storage.filename:
        return error_response("No file provided in the 'file' field", 400)
    try:
        stored_path = store_uploaded_file(uploads_directory, file_storage.filename, file_storage)
    except AttachmentError as e:
        if is_disk_full_error(e):
            return answer_disk_full(e)
        return error_response(str(e), 500)
    size_bytes = stored_path.stat().st_size
    return model_response(AttachmentUploadResponse(path=str(stored_path), size=size_bytes), 201)


def _serve_upload(uploads_directory: Path, relative_path: str) -> Response:
    resolved_path = resolve_upload_path(uploads_directory, relative_path)
    if resolved_path is None:
        return error_response(f"Attachment '{relative_path}' not found", 404)
    return send_file(resolved_path)


def _interrupt_agent_endpoint(chat_id: str) -> Response:
    """Interrupt an agent's current turn by restarting it.

    Runs ``mngr start <agent> --restart --no-resume``, which stops the agent
    (ending any in-progress turn) and starts it fresh without sending a resume
    message. Returns 404 if the agent is unknown, 400 if the agent carries the
    ``is_primary=true`` label, 500 if the restart command fails, 200 otherwise.
    With ``only_if_idle`` a chat that has not ended its turn is left alone and
    answered 409, its ``busy_with`` saying what it is doing. With ``keep_queue``
    the messages queued for the agent are resent to it as one turn after the
    restart, as the flush does, instead of dying with the process; a resend that
    fails is a 500 too, though the restart has happened. With
    ``upgrade_agent_files`` the restart rewrites the agent's mngr-written files
    while it is down (``_restart_upgrading_agent_files``), and the 200 says what
    it did with them. A body that is not an ``InterruptAgentRequest`` is a 400,
    and nothing is restarted.

    Refuses to interrupt agents carrying the ``is_primary=true`` label: that's
    the services agent for the workspace, and restarting it would stop the
    bootstrap, web, share-gateway, and other supervised services. The chat
    list the app pushes already omits ``is_primary=true`` agents (they are
    never a chat), so this is defense-in-depth for callers that hit the
    endpoint directly (curl, scripted use, etc.).

    The restart is one a request asks for (``_restart_chat_agent``): a recurrence
    call on the chat is refused as converging until the restart, and any resend,
    has ended.
    """
    _wait_for_landed_switch(chat_id)
    return _restart_chat_agent(chat_id, lambda agent_info: _interrupt_agent(chat_id, agent_info))


def _interrupt_agent(chat_id: str, agent_info: AgentInfo) -> Response:
    """The interrupt of the chat's agent, its restart registered as in flight."""
    if agent_info.labels.get("is_primary") == "true":
        return error_response(
            f"Refusing to interrupt agent '{agent_info.name}': it carries "
            "the is_primary=true label (services agent for this workspace)",
            400,
        )

    interrupt_request = _parse_interrupt_request()
    if interrupt_request.only_if_idle:
        busy_with = get_state().agent_manager.restart_busy_reason_for_chat(ChatId(chat_id))
        if busy_with is not None:
            return model_response(
                InterruptBusyResponse(
                    detail=f"Chat '{chat_id}' is {busy_with}; it was not restarted", busy_with=busy_with
                ),
                409,
            )

    is_files_upgrade_asked = interrupt_request.upgrade_agent_files
    upgrades: list[_AgentFilesUpgradeResult] = []

    if interrupt_request.keep_queue:
        watcher, restart_process, _ = _interrupt_capabilities(agent_info)
        if not is_files_upgrade_asked:
            return _restart_and_resend_queue(
                chat_id, agent_info, watcher, restart_process, lambda: _settle_after_interrupt(agent_info)
            )
        return _restart_and_resend_queue(
            chat_id,
            agent_info,
            watcher,
            lambda: _restart_upgrading_agent_files(agent_info.id, upgrades),
            lambda: _settle_after_interrupt(agent_info),
            lambda status: _agent_files_answer(status, upgrades),
        )

    agent_name = agent_info.name

    with get_state().agent_manager.letting_go_of_unrecorded_sends(agent_info.id):
        is_restarted, output = (
            _restart_upgrading_agent_files(agent_info.id, upgrades)
            if is_files_upgrade_asked
            else _restart_agent_process(agent_info.id)
        )
    if not is_restarted:
        return refusal_response(
            f"Failed to interrupt agent '{agent_name}': {output}",
            500,
            user_facing_message=("This chat's agent couldn't be restarted, so your message wasn't resent."),
        )

    _settle_after_interrupt(agent_info)

    if is_files_upgrade_asked:
        return _agent_files_answer("ok", upgrades)
    return model_response(InterruptAgentResponse(status="ok"))


def _settle_after_interrupt(agent_info: AgentInfo) -> None:
    """Settle an agent the interrupt route restarted.

    The restart abandons the session transcript mid-turn, so the
    transcript-derived activity state would stay pinned at THINKING /
    TOOL_RUNNING until the user sends another message. Reset it to IDLE
    now so the activity indicator clears immediately after the stop. The
    restart also ended any compaction, which reports no completion.
    """
    agent_manager = get_state().agent_manager
    agent_manager.reset_activity_state(agent_info.id)
    agent_manager.clear_compaction_after_interrupt(agent_info)


def _parse_interrupt_request() -> InterruptAgentRequest:
    """The interrupt's optional body: none, as the stop button posts, is the plain interrupt.

    ``parse_request_body`` requires a body, so the view parses it here, the same way: as JSON
    whatever its content type, and a body that is not the model's shape is a 400.
    """
    if not request.get_data():
        return InterruptAgentRequest()
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        raise InvalidRequestBodyError("the request body must be a JSON object")
    try:
        return InterruptAgentRequest.model_validate(body)
    except ValidationError as e:
        raise InvalidRequestBodyError(describe_validation_error(e)) from e


def _restart_agent_process(agent_id: str) -> tuple[bool, str]:
    """Run ``mngr start <agent id> --restart --no-resume``; return ``(is_restarted, output)``.

    Stops the agent (ending any in-progress turn) and relaunches it fresh without
    a resume prompt: conversation history is preserved (each harness resumes its
    own on-disk session) and the in-harness queue is dropped by the SIGKILL.
    ``output`` is stdout on success, stderr on failure (for the caller's message).
    Refused by mngr for an ``is_primary=true`` agent; callers guard that with a
    clearer 400 before calling.
    """
    result = run_local_command_modern_version(
        command=["mngr", "start", agent_id, "--restart", "--no-resume"],
        cwd=None,
        is_checked=False,
        timeout=60.0,
    )
    is_restarted = result.returncode == 0
    return is_restarted, (result.stdout.strip() if is_restarted else result.stderr.strip())


# How long ``mngr upgrade`` may take to stop, rewrite and start an agent, its waits for the agent's
# message lock and readiness included.
_AGENT_FILES_UPGRADE_TIMEOUT_SECONDS: Final[float] = 120.0
_LEAVE_STOPPED_UPGRADE_PLAN: Final[str] = "LEAVE_STOPPED"
_UNSUPPORTED_UPGRADE_SKIP_KIND: Final[str] = "UNSUPPORTED"
# Failed steps that come after ``mngr upgrade`` has swapped the files.
_UPGRADE_STEPS_FAILED_AFTER_THE_SWAP: Final[frozenset[str]] = frozenset({"READY", "UNLOCK"})
# The failed step that comes after ``mngr upgrade`` has also started the agent.
_UPGRADE_STEP_FAILED_AFTER_THE_START: Final[str] = "READY"
# A command ``mngr upgrade`` suggests, such as ``; re-create it with `mngr create a --reuse --update` ``.
_UPGRADE_COMMAND_HINT_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"; re-create it with `[^`]*`| \((?:--force|`mngr )[^)]*\)"
)


class _AgentFilesUpgradeResult(FrozenModel):
    """What ``mngr upgrade`` did with the agent an interrupt restarts."""

    agent_files: AgentFilesUpgrade = Field(description="What it did with the agent's mngr-written files")
    detail: str = Field(description="Why it left them as they were, or what failed after it rewrote them; else empty")
    is_restarted: bool = Field(description="Whether it restarted the agent")


def _restart_upgrading_agent_files(agent_id: str, upgrades: list[_AgentFilesUpgradeResult]) -> tuple[bool, str]:
    """Restart the agent with ``mngr upgrade --force``, else ``_restart_agent_process``; records it in ``upgrades``."""
    upgrade = _upgrade_agent_files(agent_id)
    upgrades.append(upgrade)
    if upgrade.is_restarted:
        return True, ""
    return _restart_agent_process(agent_id)


def _agent_files_answer(status: str, upgrades: Sequence[_AgentFilesUpgradeResult]) -> Response:
    """The interrupt's 200 to a request with ``upgrade_agent_files``: ``status`` and what the restart's upgrade did
    with the agent's files."""
    [upgrade] = upgrades
    return model_response(
        AgentFilesInterruptResponse(status=status, agent_files=upgrade.agent_files, agent_files_detail=upgrade.detail)
    )


def _upgrade_agent_files(agent_id: str) -> _AgentFilesUpgradeResult:
    """What ``mngr upgrade <agent id> --force`` did with the agent."""
    result = run_local_command_modern_version(
        command=["mngr", "upgrade", agent_id, "--force", "--format", "jsonl"],
        cwd=None,
        is_checked=False,
        timeout=_AGENT_FILES_UPGRADE_TIMEOUT_SECONDS,
    )
    for line in result.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        upgrade = _agent_files_upgrade_of(event) if isinstance(event, dict) else None
        if upgrade is not None:
            if upgrade.agent_files is AgentFilesUpgrade.UPGRADED and upgrade.detail:
                logger.warning("mngr upgrade rewrote {}'s files, then failed: {}", agent_id, upgrade.detail)
            return upgrade
    if result.is_timed_out:
        detail = f"mngr upgrade did not finish within {_AGENT_FILES_UPGRADE_TIMEOUT_SECONDS:g} s"
    else:
        detail = result.stderr.strip()[-500:] or f"mngr upgrade exited {result.returncode} and named no outcome"
    return _AgentFilesUpgradeResult(agent_files=AgentFilesUpgrade.FAILED, detail=detail, is_restarted=False)


@pure
def _agent_files_upgrade_of(event: Mapping[str, Any]) -> _AgentFilesUpgradeResult | None:
    """What one ``mngr upgrade --format jsonl`` event says was done with the agent; None for one that says nothing."""
    match event.get("event"):
        case "agent_upgraded":
            return _AgentFilesUpgradeResult(
                agent_files=AgentFilesUpgrade.UPGRADED,
                detail="",
                is_restarted=event.get("plan") != _LEAVE_STOPPED_UPGRADE_PLAN,
            )
        case "agent_current":
            return _AgentFilesUpgradeResult(agent_files=AgentFilesUpgrade.CURRENT, detail="", is_restarted=False)
        case "agent_skipped":
            return _AgentFilesUpgradeResult(
                agent_files=AgentFilesUpgrade.UNSUPPORTED
                if event.get("kind") == _UNSUPPORTED_UPGRADE_SKIP_KIND
                else AgentFilesUpgrade.FAILED,
                detail=_UPGRADE_COMMAND_HINT_PATTERN.sub("", str(event.get("detail") or "")),
                is_restarted=False,
            )
        case "agent_failed" if event.get("step") in _UPGRADE_STEPS_FAILED_AFTER_THE_SWAP:
            return _AgentFilesUpgradeResult(
                agent_files=AgentFilesUpgrade.UPGRADED,
                detail=f"{str(event.get('step')).lower()}: {event.get('error_message')}",
                is_restarted=event.get("step") == _UPGRADE_STEP_FAILED_AFTER_THE_START,
            )
        case "agent_failed":
            return _AgentFilesUpgradeResult(
                agent_files=AgentFilesUpgrade.FAILED,
                detail=f"{str(event.get('step')).lower()}: {event.get('error_message')}",
                is_restarted=False,
            )
        case "error":
            return _AgentFilesUpgradeResult(
                agent_files=AgentFilesUpgrade.FAILED, detail=str(event.get("message") or ""), is_restarted=False
            )
        case _:
            return None


def _refuse_queue_action_on_primary(agent_info: AgentInfo, action: str) -> Response | None:
    """A 400 refusing a restart-based queue action on the primary services agent, or None.

    Both queue actions restart the agent; restarting the ``is_primary=true``
    services agent would tear down the workspace's supervised services. The chat
    list the app pushes omits primary agents, so this is defense-in-depth for
    direct callers.
    """
    if agent_info.labels.get("is_primary") == "true":
        return error_response(
            f"Refusing to {action} agent '{agent_info.name}': it carries the "
            "is_primary=true label (services agent for this workspace)",
            400,
        )
    return None


def _interrupt_capabilities(
    agent_info: AgentInfo,
) -> tuple[AgentSessionWatcher, Callable[[], tuple[bool, str]], Callable[[], None]]:
    """The harness-neutral capabilities the restart-drain (the flush, and the interrupt with
    ``keep_queue``) binds for one agent: the queue mirror, a process restart
    (``mngr start --restart --no-resume``), and an activity-settle.

    The stop button and the handoff's draining step bind theirs through
    ``ChatAppState.drain_to_composer`` instead, which dispatches to the harness's interrupt.
    """
    state = get_state()
    watcher = state.get_or_create_watcher(agent_info)
    return (
        watcher,
        lambda: _restart_agent_process(agent_info.id),
        lambda: state.agent_manager.reset_activity_state(agent_info.id),
    )


def _flush_queue_endpoint(chat_id: str) -> Response:
    """Shoulder tap: restart the agent and resend the whole queue as one turn.

    Combining is required: after the restart the agent is idle, so sending the
    messages one at a time would let the first open a turn and the rest re-queue.
    Returns 404 for an unknown agent, 400 for the primary services agent, 500 if
    the restart or the resend fails, 200 otherwise. The restart is one a request
    asks for (``_restart_chat_agent``).
    """
    return _restart_chat_agent(chat_id, lambda agent_info: _flush_queue(chat_id, agent_info))


def _flush_queue(chat_id: str, agent_info: AgentInfo) -> Response:
    """The flush of the chat's agent's queue, its restart registered as in flight."""
    refusal = _refuse_queue_action_on_primary(agent_info, "flush the queue of")
    if refusal is not None:
        return refusal

    watcher, restart_process, settle_activity = _interrupt_capabilities(agent_info)
    # Empty-queue short-circuit lives HERE (not in the shared restart-drain): a flush with
    # nothing queued would resend nothing, so it is a clean no-op. The stop button, by contrast,
    # interrupts an empty-queue turn too, so the restart-drain itself never short-circuits.
    if not watcher.get_queued_block():
        return model_response(SendMessageResponse(status="ok"))

    return _restart_and_resend_queue(chat_id, agent_info, watcher, restart_process, settle_activity)


def _send_status_response(status: str) -> Response:
    return model_response(SendMessageResponse(status=status))


def _restart_and_resend_queue(
    chat_id: str,
    agent_info: AgentInfo,
    watcher: AgentSessionWatcher,
    restart_process: Callable[[], tuple[bool, str]],
    settle_activity: Callable[[], None],
    answer_success: Callable[[str], Response] = _send_status_response,
) -> Response:
    """Restart the agent, then resend whatever was queued as one turn: 500 if either fails, else
    ``answer_success`` with the send's status."""
    agent_manager: AgentManager = get_state().agent_manager
    try:
        with agent_manager.letting_go_of_unrecorded_sends(agent_info.id):
            block = restart_drain(agent_info, watcher, restart_process, settle_activity)
    except AgentRestartError as e:
        return error_response(str(e), 500)

    if block:
        sent_after = agent_manager.note_send_begun(agent_info.id)
        resend = agent_manager.send_message_kept_until_recorded(agent_info.id, agent_info.harness, block)
        if isinstance(resend, SendFailure):
            # The harness said why; passing that on rather than a generic sentence is the whole
            # point of carrying it this far.
            logger.info("Resending chat {}'s queue after its restart failed: {}", chat_id, resend.kind)
            return model_response(SendFailureResponse(detail=resend.reason, kind=resend.kind), 500)
        if resend is SendDelivery.RESENT:
            agent_manager.note_resent_send(agent_info.id, block, sent_after)
            return answer_success(RESENT_SEND_STATUS)

    return answer_success("ok")


def _shoulder_tap_atomic_endpoint(chat_id: str) -> Response:
    """Atomic shoulder tap: merge the queue into the live turn without restarting the agent.

    The gentle counterpart to :func:`_flush_queue_endpoint`: rather than SIGKILL-restart the
    agent and resend the queue, the agent's session delivers the harness's native tap and the
    agent stays alive. HOW each harness taps lives with its implementation -- claude's cancel
    chord in ``harnesses/claude/tap.py`` (``ClaudeAtomicShoulderTap``), pi's locked
    ``pi_inbox`` flush sentinel in ``harnesses/pi_coding/model.py`` (``PiAtomicShoulderTap``),
    codex's live-ledger interrupt+resend in ``harnesses/codex/session.py`` -- not here.

    Returns 404 for an unknown agent, 400 for a harness whose catalog declares no atomic tap
    or for the primary services agent, an error status when the tap failed (e.g. a claude
    dialog block maps to 409), and 200 otherwise with the harness's own verdict (``tapped``,
    ``no_open_turn``, or the benign ``send_in_flight`` no-op a raced send produces).
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    converging = _refuse_while_converging(chat_id)
    if converging is not None:
        return converging
    if not get_catalog(agent_info.harness).native_atomic_shoulder_tap_possible:
        return error_response(
            f"Agent '{agent_info.name}' runs the {agent_info.harness.value} harness, which does not "
            "support an atomic shoulder tap",
            400,
        )
    refusal = _refuse_queue_action_on_primary(agent_info, "shoulder-tap the queue of")
    if refusal is not None:
        return refusal

    # The session dispatches to the harness's native tap (claude's chord executor, pi's locked
    # inbox sentinel, codex's live-ledger interrupt+resend). A retryable refusal racing an
    # in-flight send is a benign 200 no-op status, never an error dialog -- the pushed
    # ``shoulder_tap_available`` flag already greys the button while anything is Sending.
    state = get_state()
    watcher = state.get_or_create_watcher(agent_info)
    agent_manager = state.agent_manager
    outcome = agent_manager.get_or_create_session(agent_info).shoulder_tap(
        agent_info,
        watcher,
        press_chord=lambda: agent_manager.press_key_chord_on_agent(
            AgentId(agent_info.id), get_harness_spec(agent_info.harness).cancel_chord
        ),
        send_recovery=lambda text: isinstance(
            agent_manager.send_message_to_agent(AgentId(agent_info.id), text), SendDelivery
        ),
    )
    if outcome.error_detail is not None:
        return refusal_response(
            outcome.error_detail,
            outcome.error_status_code,
            user_facing_message=_TAP_FAILURE_SENTENCES.get(outcome.status, _TAP_NOT_SENT_SENTENCE),
            kind=outcome.status,
            is_routine=outcome.status in _ROUTINE_TAP_FAILURE_STATUSES,
        )
    return model_response(
        ShoulderTapAtomicResponse(status=outcome.status, block=without_context_blocks(outcome.block))
    )


_TAP_NOT_SENT_SENTENCE: Final[str] = "Your queued messages weren't sent. They're still queued."
# What a refused shoulder tap says, by the harness's tap status: the cases differ in whether the messages went at all.
_TAP_FAILURE_SENTENCES: Final[Mapping[str, str]] = {
    "permissions_waiting": "This chat is waiting on a permission request. Answer it first.",
    "binding_not_active": "This chat's agent has to restart before queued messages can be sent this way.",
    "recovery_send_failed": "Your queued messages went through, but the agent may not have noticed them.",
}
# The refused taps that are the chat working as it should, which their sentences fully explain.
_ROUTINE_TAP_FAILURE_STATUSES: Final[frozenset[str]] = frozenset({"permissions_waiting", "binding_not_active"})


def _drain_to_composer_endpoint(chat_id: str) -> Response:
    """Interrupt to composer: interrupt the running turn and hand the queued block back, unsent.

    While the chat is connecting there is no turn to interrupt: the messages waiting for its agent
    to come up (or held for a chat still being created) are taken back and returned instead.

    Dispatches through the harness's registered interrupt-to-composer implementation (the base
    restart-drain by default; native overrides for pi, codex, and claude's empty-queue chord),
    which returns the concatenated block the frontend drops into the composer for the user to
    edit and send, rather than resent. A background-task report in the block is the exception: it
    is the agent's, not the user's, so it is sent straight back to the agent, which starts its next
    turn, and reaches the composer only if that send fails. Unlike the flush there is NO
    empty-queue short-circuit: a stop mid-turn with nothing queued still interrupts (block comes
    back empty). The endpoint binds the harness-neutral capabilities -- watcher, restart,
    activity-settle, and the native cancel keypress (routed through mngr's locked message API,
    like the tap) -- and the implementation uses whichever it needs. Returns 404 for an unknown
    agent, 400 for the primary services agent, 500 if the interrupt fails, 200 with ``{block}``
    otherwise. The interrupt is a restart a request asks for (``_restart_chat_agent``), since the
    harness's implementation may restart the agent.
    """
    agent_manager: AgentManager = get_state().agent_manager
    if _find_active_agent(chat_id) is None:
        parsed = parse_chat_ref(chat_id)
        held = None if parsed is None else agent_manager.withdraw_sends_held_for_chat_being_created(parsed)
        if held is None:
            return _chat_not_found_response(chat_id)
        return model_response(DrainToComposerResponse(block=without_context_blocks("\n".join(held))))
    return _restart_chat_agent(chat_id, _stop_agent)


def _stop_agent(agent_info: AgentInfo) -> Response:
    """Stop's interrupt of the chat's agent, its restart registered as in flight."""
    agent_manager: AgentManager = get_state().agent_manager
    refusal = _refuse_queue_action_on_primary(agent_info, "interrupt the queue of")
    if refusal is not None:
        return refusal
    # Messages still waiting for the agent to come up never reached it, and no turn of theirs is
    # running: taking them back is the whole stop.
    connecting = agent_manager.withdraw_connecting_sends(agent_info.id)
    if connecting:
        return model_response(DrainToComposerResponse(block=without_context_blocks("\n".join(connecting))))

    try:
        block = get_state().drain_to_composer(agent_info, lambda: _restart_agent_process(agent_info.id))
    except AgentRestartError as e:
        return error_response(str(e), 500)
    except OSError as e:
        logger.opt(exception=e).error("Failed to record the interrupt for agent {}", agent_info.name)
        return error_response(f"Failed to record the interrupt for agent '{agent_info.name}'", 500)

    composer_block, reports = split_background_task_reports(block)
    undelivered = [report for report in reports if not _resend_background_task_report(agent_info, report)]
    # A report the agent could not take goes to the composer rather than nowhere: it is the
    # only copy of that command's result.
    returned = "\n".join(part for part in (*undelivered, composer_block) if part)
    return model_response(DrainToComposerResponse(block=without_context_blocks(returned)))


def _resend_background_task_report(agent_info: AgentInfo, report: str) -> bool:
    """Deliver a report taken off the queue by a Stop straight back to its agent; whether it landed."""
    try:
        outcome = _deliver_message(get_state(), agent_info, report, uuid4().hex)
    except AgentNotFoundError as e:
        logger.info("Could not re-send a background-task report to {}, which no longer exists: {}", agent_info.name, e)
        return False
    except SendFailedError as send_failure:
        logger.warning("Could not re-send a background-task report to {}: {}", agent_info.name, send_failure.detail)
        return False
    if not outcome.is_delivered:
        logger.warning("Could not re-send a background-task report to {}: {}", agent_info.name, outcome)
        return False
    return True


def _switch_chat_endpoint(chat_id: str) -> Response:
    """Continue the chat on another account: a handoff to a new agent, or a rebind of the same one (spec 5.2, 6).

    The route runs draining synchronously, so its answer carries the queued text taken off
    the agent for the composer, and the remaining phases run in the background. Answers 409
    while the chat is already converging, 404 when it has no active agent, and 400 when the
    account is unknown or the chat's own.
    """
    state = get_state()
    agent_manager: AgentManager = state.agent_manager
    if not agent_manager.is_agent_list_known():
        return _agent_list_not_known_response()
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    refusal = _refuse_primary_agent(agent_info.name, agent_info.labels, "move")
    if refusal is not None:
        return refusal
    converging = _refuse_while_converging(chat_id)
    if converging is not None:
        return converging
    switch_request = parse_request_body(SwitchChatRequest)
    message_id = switch_request.message_id or uuid4().hex
    # The confirming message is the first the chat's next agent receives, so it is attributed for that agent's
    # harness (the multiplayer spec, section 5.1); the held-send listing shows it without the prefix, under the
    # sender its annotation names. The annotation is recorded once the manager has let the switch begin, which may
    # still refuse it, and before any page is told of the switch.
    attributed = (
        _attributed_send(
            state,
            switch_request.message,
            message_id,
            request_identity(),
            _is_author_prefixed(state, ChatId(chat_id), switch_request.kind),
            removals=None,
        )
        if switch_request.message
        else None
    )
    annotation = attributed.annotation if attributed is not None else None
    try:
        kind, phase, returned_block = agent_manager.begin_switch(
            ChatId(chat_id),
            switch_request.account_id,
            attributed.delivered_text if attributed is not None else "",
            message_id,
            _held_send_origin(switch_request),
            model_pick=switch_request.model,
            kind=switch_request.kind,
            on_begun=None if annotation is None else lambda: state.authors.record(ChatId(chat_id), annotation),
        )
    except ChatConvergingError as e:
        return _converging_refusal(e)
    except HandoffError as e:
        return _handoff_refusal(e)
    record_client_message_activity(
        state.shell, ChatId(chat_id), switch_request, state.is_secondary, is_owner_participant(request_identity())
    )
    agent_manager.record_message_sent(ChatId(chat_id))
    response = SwitchChatResponse(
        status="converging", kind=kind, phase=phase, returned_block=without_context_blocks(returned_block)
    )
    return model_response(response, 202)


def _cancel_handoff_endpoint(chat_id: str) -> Response:
    """Call the chat's handoff off (spec 5.6); the confirming message comes back for the composer.

    Answers 400 for a chat that is not converging and 409 once switching has begun, or when
    the switch is a rebind, which has no window to call it off in (spec 6).
    """
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return _chat_not_found_response(chat_id)
    try:
        returned_block = get_state().agent_manager.cancel_handoff(parsed)
    except ChatConvergingError as e:
        return _converging_refusal(e)
    except HandoffError as e:
        return _handoff_refusal(e)
    return model_response(
        HandoffCancelResponse(status="cancelled", returned_block=without_context_blocks(returned_block))
    )


def _retry_handoff_endpoint(chat_id: str) -> Response:
    """Run a failed switch's last step again on an account: a handoff's create (spec 5.10) or a rebind's restart (spec 6).

    400 unless the chat is in the failed phase, and for a rebind when the account is not on the
    agent's own harness and lane.
    """
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return _chat_not_found_response(chat_id)
    retry_request = parse_request_body(HandoffRetryRequest)
    try:
        phase = get_state().agent_manager.retry_handoff(parsed, retry_request.account_id, retry_request.kind)
    except HandoffError as e:
        return _handoff_refusal(e)
    return model_response(HandoffRetryResponse(status="converging", phase=phase), 202)


def _arm_limit_retry_endpoint(chat_id: str) -> Response:
    """Arm the chat's retry of the messages a usage limit refused, sent once the limit resets; 409 when the failure is
    not one a retry can answer (``AgentManager.arm_limit_retry``)."""
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return _chat_not_found_response(chat_id)
    retry_request = parse_request_body(LimitRetryRequest)
    try:
        retry = get_state().agent_manager.arm_limit_retry(parsed, retry_request.failed_event_id)
    except LimitRetryRefusedError as e:
        return error_response(str(e), 409)
    return model_response(LimitRetryResponse(limit_retry=retry))


def _disarm_limit_retry_endpoint(chat_id: str) -> Response:
    """Call the chat's armed usage-limit retry off; answers 200 for a chat with none too."""
    parsed = parse_chat_ref(chat_id)
    if parsed is None:
        return _chat_not_found_response(chat_id)
    get_state().agent_manager.disarm_limit_retry(parsed)
    return model_response(OkResponse())


def _chat_agent_not_found_response(chat_id: str, agent_id: str) -> Response:
    return refusal_response(
        f"Chat '{chat_id}' has no agent '{agent_id}'",
        404,
        user_facing_message="This side conversation is no longer available.",
        kind="side_conversation_gone",
        is_routine=True,
    )


def _find_chat_agent(chat_id: str, agent_id: str) -> ChatSegmentInfo | Response:
    """The agent ``agent_id`` of chat ``chat_id`` (an archived member included), or the 404 that says which of the two is missing."""
    parsed = parse_chat_ref(chat_id)
    agent_manager: AgentManager = get_state().agent_manager
    segments = agent_manager.get_chat_segments(parsed) if parsed is not None else None
    if segments is None:
        return _chat_not_found_response(chat_id)
    segment = next((candidate for candidate in segments if candidate.agent.id == agent_id), None)
    if segment is None:
        return _chat_agent_not_found_response(chat_id, agent_id)
    return segment


def _get_subagent_events(chat_id: str, agent_id: str, subagent_session_id: str) -> Response:
    """Get events for one subagent session of one agent of a chat, from that agent's own segment."""
    segment = _find_chat_agent(chat_id, agent_id)
    if isinstance(segment, Response):
        return segment

    reader = _segment_reader(get_state(), segment)
    events = reader.get_all_events(session_id=subagent_session_id)

    # Include metadata in the response
    metadata = reader.get_subagent_metadata(subagent_session_id)

    return json_response({"events": events, "metadata": metadata})


def _stream_subagent_events(chat_id: str, agent_id: str, subagent_session_id: str) -> Response:
    """SSE stream for a subagent's new events, filtered by session_id.

    An archived agent's segment never changes, so its stream carries nothing but keepalives;
    the route keeps one shape for every member.
    """
    segment = _find_chat_agent(chat_id, agent_id)
    if isinstance(segment, Response):
        return segment

    state = get_state()
    event_queue = _open_chat_stream(state, chat_id, lambda: _segment_reader(state, segment))

    return _sse_response(
        state,
        chat_id,
        event_queue,
        lambda event: event.get("agent_id") == segment.agent.id and event.get("session_id") == subagent_session_id,
    )


def _get_screen_capture(chat_id: str) -> Response:
    """Capture the tmux pane content for an agent.

    Returns the visible screen content (and optionally scrollback) as plain
    text. Useful for seeing what's on an agent's terminal when it has no
    Claude session data (e.g., the agent crashed on startup).
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)

    session_name = agent_tmux_session_name(agent_info.name)
    include_scrollback = request.args.get("scrollback", "false").lower() == "true"
    scrollback_flag = ["-S", "-"] if include_scrollback else []
    command = ["tmux", "capture-pane", "-t", session_name, *scrollback_flag, "-p"]

    result = run_local_command_modern_version(
        command=command,
        cwd=None,
        is_checked=False,
        timeout=5.0,
    )
    if result.returncode != 0:
        return model_response(ScreenCaptureResponse(screen=None, error=f"tmux session not found: {session_name}"))
    return model_response(ScreenCaptureResponse(screen=result.stdout))


_CreatedT = TypeVar("_CreatedT")


def _created_or_refusal(create: Callable[[], _CreatedT]) -> _CreatedT | Response:
    """Run one create of a chat: what it answers, else its refusal as the create route answers it (a taken name is
    a 409, anything else the manager refused a 400 with its reason, and a ``kind`` beside it when the account is the
    reason)."""
    try:
        return create()
    except AgentNameConflictError as e:
        return error_response(str(e), 409)
    except NoProviderAccountError as e:
        return refusal_response(
            str(e), 400, user_facing_message=str(e), kind=NO_PROVIDER_ACCOUNT_CREATE_REFUSAL_KIND, is_routine=True
        )
    except SignedOutAccountError as e:
        return refusal_response(
            str(e), 400, user_facing_message=str(e), kind=ACCOUNT_SIGNED_OUT_SEND_FAILURE_KIND, is_routine=True
        )
    except AgentCreationError as e:
        if e.user_facing_message is None:
            return refusal_response(str(e), 400, user_facing_message=CHAT_NOT_STARTED_SENTENCE)
        return refusal_response(str(e), 400, user_facing_message=e.user_facing_message, is_routine=e.is_routine)
    except (OSError, ValueError) as e:
        return refusal_response(str(e), 400, user_facing_message=CHAT_NOT_STARTED_SENTENCE)


def _run_create_chat() -> CreatedChat | Response:
    """Create a new chat, as an agent in the primary agent's work directory.

    One endpoint for every harness: the ``chat`` role is the same, and the account the
    chat is bound to (the request's ``account_id``, else the most recently used one)
    decides which harness template the server stacks under it. A request naming a
    ``chat_id`` launches a chat minted earlier -- a seeded one awaiting its first send, or one
    whose create failed -- under that id, keeping the name it was minted with.

    The chat's display name is minted here (server-side) when the request names
    none: the first free "Chat N", whatever harness the account runs on, counted
    against every name on the machine -- agents and in-flight creates -- so
    simultaneous creates cannot both mint "Chat 1". An explicitly requested name
    that collides answers 409 so the caller can retry with another. The response
    carries the resulting name pair (canonical ``name`` + human-readable
    ``display_name``) beside the chat's id.

    A chat created with a ``project_id`` carries it in the agent's ``project``
    label, which records where it was started (mngr propagates the label to the
    agent's own children); it is a label on the created agent, not part of the
    chat's identity.

    With ``should_wait`` the answer comes once the create has finished: the chat's identity
    as before when it landed, a 500 carrying the create's own reason when it failed, and a
    504 when it is still running at the wait's ceiling. That is how a caller outside the
    workspace (the Imbue Studio app's assist and update chats, through
    ``system/scripts/message_chat.py --create``) holds its "starting..." state until the
    chat exists, without polling.
    """
    state = get_state()
    agent_manager: AgentManager = state.agent_manager
    create_request = parse_request_body(CreateChatRequest)
    identity = request_identity()
    # The first message's id, which its bubble carries. The message rides the create (or follows it, on a thread
    # with no identity of its own), so who sent it is attributed here: the agent is handed the prefixed words, and
    # the annotation is recorded under this id as soon as the chat has an id; what a room message's mentions do
    # runs once it has landed.
    first_message_id = uuid4().hex
    attributed = (
        _attributed_send(
            state,
            create_request.message,
            first_message_id,
            identity,
            is_prefixed=create_request.kind is not ChatKind.ROOM,
            removals=None,
        )
        if create_request.message
        else None
    )
    on_message_delivered = (
        _room_first_message_hook(state, create_request.message, identity, current_app.app_context())
        if create_request.kind is ChatKind.ROOM
        else None
    )
    created = _created_or_refusal(
        lambda: agent_manager.create_chat(
            create_request.name,
            # A client asks for no templates: the manager adds `fast` itself, from the
            # workspace's fast-mode limit (``launch_role_templates``).
            extra_role_templates=(),
            project_id=create_request.project_id,
            account_id=create_request.account_id,
            chat_id=create_request.chat_id,
            message=attributed.delivered_text if attributed is not None else "",
            labels=create_request.labels,
            model_pick=create_request.model,
            kind=create_request.kind,
            message_id=first_message_id,
            on_message_delivered=on_message_delivered,
        )
    )
    if isinstance(created, Response):
        return created
    if attributed is not None and attributed.annotation is not None:
        state.authors.record(created.chat_id, attributed.annotation)
    _note_chat_started_by_a_person(state, created.chat_id, create_request.kind, create_request.client_id)
    if create_request.kind is not ChatKind.ROOM:
        _consider_naming_chat(state, created.chat_id, create_request.message)
        if create_request.message:
            _advance_first_run_tree(
                state,
                created.chat_id,
                create_request.message,
                create_request.client_id,
                is_owner_participant(identity),
            )
        _bubble_new_chats_first_message(state, created, create_request.message, identity, first_message_id)
    if not create_request.should_wait:
        return created
    outcome = agent_manager.wait_for_chat_creation(created.chat_id, CHAT_CREATION_WAIT_TIMEOUT_SECONDS)
    if outcome is None:
        detail = f"Chat {created.display_name!r} is still being created; its window will show how that ends"
        return error_response(detail, 504)
    if not outcome.is_created:
        detail = outcome.error or f"Creating chat {created.display_name!r} failed"
        return error_response(detail, 500)
    return created


def _note_chat_started_by_a_person(state: ChatAppState, chat_id: ChatId, kind: ChatKind, client_id: str) -> None:
    """Set the ``second_chat_started`` onboarding marker when the chat just made, by the create route or by an
    intake, is an agent chat a person asked for (the request names the client it came from; a script's names
    none) while another chat a person talks to exists. Launching the one chat a workspace opened on, seeded and
    awaiting its first send, is no second chat: the chat made is never counted as the other one."""
    if kind is ChatKind.ROOM or not client_id:
        return
    if state.agent_manager.has_person_chat_other_than(chat_id):
        set_onboarding_marker(Marker.SECOND_CHAT_STARTED)


def _bubble_new_chats_first_message(
    state: ChatAppState, created: CreatedChat, message: str, identity: RequestIdentity, message_id: str
) -> None:
    """Raise the bubble a new agent chat's first message is due (the multiplayer spec, section 6.5): the message
    rides or follows the create rather than a send, so it is posted here, under the chat's minted title, as the
    create is accepted; its mentions act on nothing, since the chat is an agent's. A room's first message raises
    its bubble once it has landed (``_act_on_room_first_message``), with its mentions. A create no proxy stamped
    (a script's ``--create``) raises none."""
    if not message or state.tray_feed is None or not identity.is_header_present:
        return
    state.tray_feed.post_bubble(
        participant_key_of(identity),
        created.chat_id,
        created.display_name,
        message,
        message_id,
        (),
        BubbleKind.MESSAGE,
    )


def _act_on_room_first_message(
    state: ChatAppState,
    message: str,
    identity: RequestIdentity,
    app_context: AppContext,
    chat_id: ChatId,
    message_id: str,
) -> None:
    """What a new room's first message does once it has landed: what a message-route send's does (its bubble, its
    mentions), for the sender the create's request vouched for, under the app's context, since the create's thread
    has none of its own."""
    with app_context:
        _act_on_accepted_send(state, chat_id, message_id, message, identity)


def _room_first_message_hook(
    state: ChatAppState, message: str, identity: RequestIdentity, app_context: AppContext
) -> Callable[[ChatId, str], None]:
    """The hook the create route hands the manager for a room's first message, bound to the sender and the app."""
    return lambda chat_id, message_id: _act_on_room_first_message(
        state, message, identity, app_context, chat_id, message_id
    )


def _create_chat() -> Response:
    """``POST /api/chats/create``: the created chat's id and name pair, or the refusal."""
    created = _run_create_chat()
    if isinstance(created, Response):
        return created
    response = CreateChatResponse(chat_id=created.chat_id, name=created.name, display_name=created.display_name)
    return model_response(response, 201)


def _awaiting_chat_for_empty_list() -> Response:
    """``POST /api/chats/awaiting``: the chat a chat list with none to show opens on, waiting for its first send.

    Nothing is written until that send launches it, so a list that shows it and is closed leaves no chat behind
    after a restart of this app. Answers the chat's id and name pair; 503 until the agent list has been read.
    """
    agent_manager: AgentManager = get_state().agent_manager
    if not agent_manager.is_agent_list_known():
        return _agent_list_not_known_response()
    provisional = agent_manager.awaiting_chat_for_empty_list()
    response = CreateChatResponse(
        chat_id=provisional.chat_id,
        name=canonical_agent_name(provisional.name),
        display_name=provisional.name,
    )
    return model_response(response)


def _hand_over_to_first_chat() -> Response:
    """``POST /api/chats/first-chat-handover``: leave a turn and a first message for the workspace's first chat.

    The body is a :class:`FirstChatHandover`; the installer posts one at the end of a workspace created with an
    app. Answers what became of it (``first_boot_welcome.hand_over_to_first_chat``): ``taken`` with the chat's id
    when the first-run chat is open and nobody has sent to it, ``kept`` while that chat is still owed, and
    ``not_taken``, with nothing changed, otherwise. Like every create, 503 until the agent list has been read
    from mngr once. Only a program inside the workspace may call it: a request a proxy stamped is answered 403.
    """
    refusal = forbid_unless_inside_the_workspace()
    if refusal is not None:
        return refusal
    agent_manager: AgentManager = get_state().agent_manager
    if not agent_manager.is_agent_list_known():
        return _agent_list_not_known_response()
    handover = parse_request_body(FirstChatHandover)
    return model_response(
        hand_over_to_first_chat(agent_manager, Path.cwd() / OWES_WELCOME_CHAT_RELATIVE_PATH, handover)
    )


# The intake (post-launch-paths plan sections 3.5 and 3.6): text entering a chat from outside a chat page.


class _ResolvedIntakeChat(FrozenModel):
    """Where an intake's text goes once its target is read: a chat, a pick the user makes, or a chat to create."""

    chat_id: ChatId | None = Field(description="The receiving chat; None for a pick or a create")
    needs_pick: bool = Field(default=False, description="Whether several chats qualify and the user chooses")
    is_sent_with_create: bool = Field(
        default=False,
        description="Whether the chat was created for the text, as its first message: nothing is left to send or hold",
    )
    is_agent_chat_made_for_it: bool = Field(
        default=False,
        description="Whether reading the target made the receiving chat, as an agent's, rather than found it",
    )


def _agent_chat_snapshot(agent_manager: AgentManager, chat_id: ChatId) -> ChatSnapshot | None:
    return agent_manager.get_chat_snapshot(str(chat_id))


def _main_or_most_recent_intake_chat(
    agent_manager: AgentManager, snapshots: Sequence[ChatSnapshot]
) -> _ResolvedIntakeChat:
    main_id = agent_manager.get_main_chat_id()
    if main_id is not None:
        return _ResolvedIntakeChat(chat_id=main_id)
    return _ResolvedIntakeChat(chat_id=most_recently_messaged_chat_id(snapshots))


def _lounge_or_refusal(state: ChatAppState) -> _ResolvedIntakeChat | Response:
    """The Lounge, made when there is none (the multiplayer spec, section 7.5), or the refusal: a secondary chat
    makes no room, and a room's create may be refused as the create route refuses one."""
    if state.lounge is None:
        return error_response("A secondary chat has no Lounge", 403)
    lounge_id = _created_or_refusal(state.lounge.ensure)
    if isinstance(lounge_id, Response):
        return lounge_id
    return _ResolvedIntakeChat(chat_id=lounge_id)


def _find_chat_about_app(agent_manager: AgentManager, app: str, title: str) -> ChatId | None:
    """The chat about an app (the multiplayer spec, section 9.2): the chat labelled ``app_chat`` with the app's
    registered name (so a renamed app keeps its chat), else the one titled ``title`` by the rule the create refuses a
    taken name by (``is_name_conflict``: canonical forms compared case-insensitively, so "docs chat" is found rather
    than refused), of either kind or still being made; None when there is none."""
    snapshots = agent_manager.get_chat_snapshots()
    provisional = agent_manager.get_provisional_chats()
    for is_match in (
        lambda chat_labels, chat_title: chat_labels.get(APP_CHAT_LABEL) == app,
        lambda chat_labels, chat_title: is_name_conflict(title, (chat_title,)),
    ):
        for snapshot in snapshots:
            if is_match(snapshot.labels, snapshot.title):
                return snapshot.chat_id
        for chat in provisional:
            if is_match(chat.labels, chat.name):
                return chat.chat_id
    return None


def _app_chat_or_refusal(state: ChatAppState, intake: IntakeRequest) -> _ResolvedIntakeChat | Response:
    """The chat about an app (``_find_chat_about_app``); else one created with its title and label on the default
    account (never auto-named, since the title is not a "Chat N"); with nothing signed in, a chat awaiting its first
    send under them, whose page asks for a provider. The refusals are the create route's."""
    if not intake.app or not intake.app_display_name:
        return error_response("A chat about an app names the app and its display name", 400)
    title = app_chat_title(intake.app_display_name)
    labels = {APP_CHAT_LABEL: intake.app}
    agent_manager = state.agent_manager
    found = _find_chat_about_app(agent_manager, intake.app, title)
    if found is not None:
        return _ResolvedIntakeChat(chat_id=found)
    account = _resolve_intake_account(intake)
    if isinstance(account, Response):
        return account
    if account is None:
        minted = _created_or_refusal(lambda: agent_manager.mint_awaiting_chat("", name=title, labels=labels))
        if isinstance(minted, Response):
            return minted
        return _ResolvedIntakeChat(chat_id=minted.chat_id, is_agent_chat_made_for_it=True)
    created = _created_or_refusal(lambda: agent_manager.create_chat(title, account_id=account, labels=labels))
    if isinstance(created, Response):
        return created
    return _ResolvedIntakeChat(chat_id=created.chat_id, is_agent_chat_made_for_it=True)


def _can_chat_take_an_ask(agent_manager: AgentManager, chat_id: ChatId) -> bool:
    """Whether an ask goes to the chat: it is an agent chat, which takes the ask as a message, or one whose create is
    running, for which the ask is held like any send to a chat that is not yet an agent (the root that applies it
    sends it when the agent is up by then, else leaves it in that chat's composer). A room has no agent to do the
    work, and a chat awaiting its first send or left by a failed create is launched by its own page, not by a
    message from elsewhere."""
    snapshot = _agent_chat_snapshot(agent_manager, chat_id)
    if snapshot is not None:
        return snapshot.kind is ChatKind.AGENT
    provisional = agent_manager.get_provisional_chat(str(chat_id))
    return (
        provisional is not None
        and provisional.kind is ChatKind.AGENT
        and provisional.phase is ProvisionalChatPhase.CREATING
    )


def _app_ask_chat_or_refusal(state: ChatAppState, intake: IntakeRequest) -> _ResolvedIntakeChat | Response:
    """The chat an ask from a page of an app (an ``app_chat`` intake with a text) goes to: the chat about the app
    (``_find_chat_about_app``) when it can take a message; with none, one created with the app chat's title and label
    on the default account, the ask its first message (never auto-named). The ``main_chat`` rules apply wherever that
    cannot be: the chat about the app cannot take a message, nothing is signed in, the text is a draft (a chat is
    created by its first message, which a draft is not), or the create is refused."""
    if not intake.app or not intake.app_display_name:
        return error_response("An ask about an app names the app and its display name", 400)
    agent_manager = state.agent_manager
    title = app_chat_title(intake.app_display_name)
    found = _find_chat_about_app(agent_manager, intake.app, title)
    if found is not None:
        # A chat about the app that cannot take a message is left as it is, with no second one made beside it.
        if _can_chat_take_an_ask(agent_manager, found):
            return _ResolvedIntakeChat(chat_id=found)
        return _main_or_most_recent_intake_chat(agent_manager, agent_manager.get_chat_snapshots())
    account = _resolve_intake_account(intake)
    if isinstance(account, Response):
        return account
    if account is None or intake.is_draft:
        return _main_or_most_recent_intake_chat(agent_manager, agent_manager.get_chat_snapshots())
    created = _create_chat_with_intake_text(state, intake, account, name=title, labels={APP_CHAT_LABEL: intake.app})
    if isinstance(created, Response):
        logger.warning(
            "Failed to create the chat about {} for an ask ({}); it follows the main chat's rules: {}",
            intake.app,
            created.status_code,
            created.get_data(as_text=True),
        )
        return _main_or_most_recent_intake_chat(agent_manager, agent_manager.get_chat_snapshots())
    return _ResolvedIntakeChat(chat_id=created.chat_id, is_sent_with_create=True, is_agent_chat_made_for_it=True)


def _resolve_intake_chat(state: ChatAppState, intake: IntakeRequest) -> _ResolvedIntakeChat | Response:
    """The chat an intake's target names (spec 3.5), or the 404 for an explicit chat the app does not list.

    ``new_chat`` answers no chat: the caller creates or mints one. ``current_chat``,
    ``main_chat`` and ``chat_selector`` fall back to that when nothing qualifies; ``lounge`` is the Lounge, made
    when there is none, and ``app_chat`` the chat about the named app: with no text, made when there is none; with
    a text (an ask), that chat when it can take a message, else what ``main_chat`` answers.
    """
    agent_manager = state.agent_manager
    snapshots = agent_manager.get_chat_snapshots()
    match intake.target:
        case IntakeTarget.LOUNGE:
            return _lounge_or_refusal(state)
        case IntakeTarget.APP_CHAT:
            if intake.message:
                return _app_ask_chat_or_refusal(state, intake)
            return _app_chat_or_refusal(state, intake)
        case IntakeTarget.CHAT:
            parsed = parse_chat_ref(intake.chat_id)
            if parsed is None or not agent_manager.knows_chat(parsed):
                return refusal_response(
                    f"Chat '{intake.chat_id}' not found",
                    404,
                    user_facing_message=INTAKE_CHAT_GONE_SENTENCE,
                    kind=CHAT_GONE_KIND,
                    is_routine=True,
                )
            return _ResolvedIntakeChat(chat_id=parsed)
        case IntakeTarget.CURRENT_CHAT:
            selected = chat_id_selected_by_window_path(intake.window_path)
            if selected is not None and agent_manager.knows_chat(selected):
                return _ResolvedIntakeChat(chat_id=selected)
            return _main_or_most_recent_intake_chat(agent_manager, snapshots)
        case IntakeTarget.MAIN_CHAT:
            return _main_or_most_recent_intake_chat(agent_manager, snapshots)
        case IntakeTarget.CHAT_SELECTOR:
            if len(snapshots) > 1:
                return _ResolvedIntakeChat(chat_id=None, needs_pick=True)
            return _ResolvedIntakeChat(chat_id=snapshots[0].chat_id if snapshots else None)
        case IntakeTarget.NEW_CHAT:
            return _ResolvedIntakeChat(chat_id=None)
        case _ as unreachable:
            assert_never(unreachable)


def _resolve_intake_account(intake: IntakeRequest) -> str | Response | None:
    """The account a new chat starts on: the named one (its error is the caller's, a 400), else the default,
    else None when nothing is signed in."""
    try:
        return resolve_binding(intake.account_id).id
    except (AccountError, BindingError) as e:
        if intake.account_id:
            return refusal_response(str(e), 400, user_facing_message=e.user_facing_message, is_routine=e.is_routine)
        logger.debug("No account for a new chat's intake; the chat waits for its first send: {}", e)
        return None


def _deliver_intake_send(
    state: ChatAppState, chat_id: ChatId, intake: IntakeRequest, identity: RequestIdentity
) -> _SendRefused | None:
    """Send an intake's text to a chat that is an agent through the ordinary send path, attributed to the sender
    ``identity`` vouches for and acted on for its mentions as a message-route send is; None when it landed (or was
    held for a converging chat), else the refusal: what the message route would answer, and under which status."""
    message_id = uuid4().hex
    send_message_request = SendMessageRequest(
        message=intake.message, message_id=message_id, client_id=intake.client_id, desktop_id=intake.desktop_id
    )
    _consider_naming_chat(state, chat_id, intake.message)
    attributed = _attribution_for_chat(state, chat_id, intake.message, message_id, identity)
    delivered_text = _recorded_delivery(state, chat_id, attributed)
    accepted = _send_to_chat(
        state,
        chat_id,
        send_message_request,
        message_id,
        is_refused_on_signed_out_account=True,
        delivered_text=delivered_text,
        is_sent_by_owner=is_owner_participant(identity),
    )
    if isinstance(accepted, _SendRefused):
        return accepted
    if not accepted.is_withdrawn:
        _advance_first_run_tree(state, chat_id, intake.message, intake.client_id, is_owner_participant(identity))
        _note_told_of_removals(state, chat_id, attributed)
    _act_on_accepted_send(state, chat_id, message_id, intake.message, identity)
    return None


def _hold_intake_send_for_chat_being_created(
    state: ChatAppState, chat_id: ChatId, intake: IntakeRequest, identity: RequestIdentity
) -> bool:
    """Hold the text an intake sends for the agent a chat's running create lands as, as the message route holds a
    send to such a chat; False for a draft, for no text, and when the chat is not being created."""
    # Attributed only for a chat being created: the annotation is a file under the chat's folder.
    if intake.is_draft or not intake.message or not _is_chat_being_created(state.agent_manager, chat_id):
        return False
    message_id = uuid4().hex
    send_message_request = SendMessageRequest(
        message=intake.message, message_id=message_id, client_id=intake.client_id, desktop_id=intake.desktop_id
    )
    attributed = _attribution_for_chat(state, chat_id, intake.message, message_id, identity)
    is_held = _hold_send_for_chat_being_created(
        state, chat_id, send_message_request, _recorded_delivery(state, chat_id, attributed), message_id, identity
    )
    if is_held:
        _note_told_of_removals(state, chat_id, attributed)
    return is_held


def _log_undelivered_intake_send(
    app_context: AppContext, state: ChatAppState, chat_id: ChatId, intake: IntakeRequest, identity: RequestIdentity
) -> None:
    """The send of an intake nobody waits on, run under the app's context (the send path resolves the agent through
    the current app) with the identity the request thread read: its failure is a warning in the log."""
    with app_context:
        failure = _deliver_intake_send(state, chat_id, intake, identity)
    if failure is not None:
        logger.warning(
            "An intake's send to chat {} was not delivered ({}): {}",
            chat_id,
            failure.status,
            failure.answer.detail,
        )


def _deliver_intake_send_in_background(
    state: ChatAppState, chat_id: ChatId, intake: IntakeRequest, identity: RequestIdentity
) -> None:
    threading.Thread(
        target=_log_undelivered_intake_send,
        args=(current_app.app_context(), state, chat_id, intake, identity),
        name=f"intake-send-{chat_id}",
        daemon=True,
    ).start()


def _finish_intake_send(state: ChatAppState, chat_id: ChatId, intake: IntakeRequest) -> _SendRefused | None:
    """Deliver an intake's send to a chat that is an agent, awaited or not; None when nothing failed here."""
    identity = request_identity()
    if intake.is_delivery_awaited:
        return _deliver_intake_send(state, chat_id, intake, identity)
    _deliver_intake_send_in_background(state, chat_id, intake, identity)
    return None


def _intake_chat() -> Response:
    """``POST /api/chats/intake``: text entering a chat from outside a chat page (post-launch-paths plan 3.5).

    Answers the pure path the shell opens or navigates a window at: ``/?chat=<id>`` for a send
    or a create the server finished, ``/?chat=<id>&intake=<token>`` for a draft or a first
    message the page has to finish, ``/?intake=<token>`` for a choice the user makes.
    """
    state = get_state()
    agent_manager = state.agent_manager
    if not agent_manager.is_agent_list_known():
        not_known = _agent_list_not_known_answer(INTAKE_CHAT_STARTING_SENTENCE)
        return model_response(
            IntakeRefusalResponse(
                **not_known.model_dump(),
                retry_advice=IntakeRetryAdvice.SOON if not_known.kind == CHAT_STARTING_KIND else None,
            ),
            503,
        )
    # Named before the chat is resolved: resolving an ask may create its chat with the text as the first message.
    intake = parse_request_body(IntakeRequest)
    resolved = _resolve_intake_chat(state, intake)
    if isinstance(resolved, Response):
        return resolved
    if resolved.needs_pick:
        # A choice is worth asking for only with something to deliver: with no text the root is shown as it is.
        if not intake.message:
            return model_response(IntakeResponse(path=intake_path(None, None)))
        token = state.pending_intakes.mint(intake, None, needs_pick=True)
        return model_response(IntakeResponse(path=intake_path(None, token)))
    if resolved.chat_id is None:
        return _intake_into_new_chat(state, intake)
    if resolved.is_agent_chat_made_for_it:
        _note_chat_started_by_a_person(state, resolved.chat_id, ChatKind.AGENT, intake.client_id)
    if resolved.is_sent_with_create:
        return model_response(IntakeResponse(path=intake_path(resolved.chat_id, None)))
    if intake.target is IntakeTarget.APP_CHAT and not intake.message:
        # Held even with nothing sent: the root applies it to prefill the composer with the lead-in that names
        # the app (the agent otherwise cannot tell what "make it blue" is about), set its hint, and focus it.
        prefilled = intake.model_copy_update(
            to_update(intake.field_ref().message, app_chat_prefill(intake.app_display_name)),
            to_update(intake.field_ref().is_draft, True),
        )
        hint = app_chat_hint(intake.app_display_name)
        token = state.pending_intakes.mint(prefilled, resolved.chat_id, needs_pick=False, hint=hint)
        return model_response(IntakeResponse(path=intake_path(resolved.chat_id, token)))
    return _intake_into_listed_chat(state, resolved.chat_id, intake)


def _create_chat_with_intake_text(
    state: ChatAppState,
    intake: IntakeRequest,
    account: str,
    # The chat's title; empty mints the first free "Chat N".
    name: str,
    labels: Mapping[str, str],
) -> CreatedChat | Response:
    """Create a chat on ``account`` whose first message is the intake's text, attributed to the sender the request
    vouches for and raising the bubble a new chat's first message is due; the refusals are the create route's."""
    identity = request_identity()
    message_id = uuid4().hex
    attributed = _attributed_send(state, intake.message, message_id, identity, is_prefixed=True, removals=None)
    created = _created_or_refusal(
        lambda: state.agent_manager.create_chat(
            name, account_id=account, message=attributed.delivered_text, labels=labels, message_id=message_id
        )
    )
    if isinstance(created, Response):
        return created
    if attributed.annotation is not None:
        state.authors.record(created.chat_id, attributed.annotation)
    _bubble_new_chats_first_message(state, created, intake.message, identity, message_id)
    return created


def _intake_into_new_chat(state: ChatAppState, intake: IntakeRequest) -> Response:
    """The ``new_chat`` rules (spec 3.5): with an account and a send, the chat is created with the text as its
    first message; otherwise a chat awaiting its first send is minted and the intake held for it."""
    agent_manager = state.agent_manager
    account = _resolve_intake_account(intake)
    if isinstance(account, Response):
        return account
    if account is not None and not intake.is_draft:
        created = _create_chat_with_intake_text(state, intake, account, name="", labels={})
        if isinstance(created, Response):
            return created
        _note_chat_started_by_a_person(state, created.chat_id, ChatKind.AGENT, intake.client_id)
        _consider_naming_chat(state, created.chat_id, intake.message)
        return model_response(IntakeResponse(path=intake_path(created.chat_id, None)))
    minted = agent_manager.mint_awaiting_chat(account or "")
    _note_chat_started_by_a_person(state, minted.chat_id, ChatKind.AGENT, intake.client_id)
    token = state.pending_intakes.mint(intake, minted.chat_id, needs_pick=False)
    return model_response(IntakeResponse(path=intake_path(minted.chat_id, token)))


def _intake_into_listed_chat(state: ChatAppState, chat_id: ChatId, intake: IntakeRequest) -> Response:
    """An intake that resolved to a chat the app lists: an empty text is nothing to send or draft, so the answer is
    the chat's path alone (spec section 10); a send to a chat whose agent is being created is kept for that agent;
    a draft, or a chat with no agent on its way, is held for the root; else the text goes through the ordinary
    send path."""
    if not intake.message:
        return model_response(IntakeResponse(path=intake_path(chat_id, None)))
    if _hold_intake_send_for_chat_being_created(state, chat_id, intake, request_identity()):
        return model_response(IntakeResponse(path=intake_path(chat_id, None)))
    if intake.is_draft or _agent_chat_snapshot(state.agent_manager, chat_id) is None:
        token = state.pending_intakes.mint(intake, chat_id, needs_pick=False)
        return model_response(IntakeResponse(path=intake_path(chat_id, token)))
    failure = _finish_intake_send(state, chat_id, intake)
    if failure is not None:
        return _as_intake_refusal(failure)
    return model_response(IntakeResponse(path=intake_path(chat_id, None)))


def _as_intake_refusal(send_refusal: _SendRefused) -> Response:
    """A refused send as the intake answers it: the send path's sentences talk about the composer, which a text sent
    from outside a chat page never sat in, so they give way to the intake's own, except for a signed-out account, whose
    sentence names no composer."""
    answer = send_refusal.answer
    retry_advice: IntakeRetryAdvice | None = None
    if answer.kind == CHAT_GONE_KIND:
        sentence = INTAKE_CHAT_GONE_SENTENCE
        is_routine = True
    elif answer.kind == ACCOUNT_SIGNED_OUT_SEND_FAILURE_KIND and answer.user_facing_message:
        sentence = answer.user_facing_message
        is_routine = True
    else:
        sentence = INTAKE_NOT_TAKEN_SENTENCE
        is_routine = False
        retry_advice = IntakeRetryAdvice.NOW
    return model_response(
        IntakeRefusalResponse(
            detail=answer.detail,
            user_facing_message=sentence,
            routine=True if is_routine else None,
            kind=answer.kind,
            retry_advice=retry_advice,
        ),
        send_refusal.status,
    )


def _pending_intake_not_found_response(token: str) -> Response:
    return error_response(f"No pending intake '{token}': it was applied, dismissed, or expired", 404)


def _get_pending_intake(token: str) -> Response:
    """``GET /api/chats/intakes/<token>``: what the chat root has to do about a held intake; 404 once it is gone."""
    pending = get_state().pending_intakes.get(token)
    if pending is None:
        return _pending_intake_not_found_response(token)
    view = PendingIntakeView(
        message=pending.request.message,
        is_draft=pending.request.is_draft,
        needs_pick=pending.needs_pick,
        chat_id=str(pending.chat_id) if pending.chat_id is not None else None,
        hint=pending.hint or None,
    )
    return model_response(view)


def _picked_chat_id(agent_manager: AgentManager, apply_request: IntakeApplyRequest) -> ChatId | Response:
    """The chat a pick names: one of the chats that are agents, else the 400 that says so."""
    picked = parse_chat_ref(apply_request.chat_id)
    if picked is None or _agent_chat_snapshot(agent_manager, picked) is None:
        return error_response("A pick names one of the chats that can take a message", 400)
    return picked


def _apply_pending_intake(token: str) -> Response:
    """``POST /api/chats/intakes/<token>/apply``: finish a held intake on the chat it resolved to, or the one the
    user picked (post-launch-paths plan 3.6.1). The token is consumed first, so a second apply is a 404."""
    state = get_state()
    agent_manager = state.agent_manager
    apply_request = parse_request_body(IntakeApplyRequest)
    held = state.pending_intakes.get(token)
    if held is None:
        return _pending_intake_not_found_response(token)
    # A refused pick leaves the intake held, so the picker can be answered again.
    chat_id = _picked_chat_id(agent_manager, apply_request) if held.needs_pick else held.chat_id
    if isinstance(chat_id, Response):
        return chat_id
    pending = state.pending_intakes.take(token)
    if pending is None:
        return _pending_intake_not_found_response(token)
    if chat_id is None or not agent_manager.knows_chat(chat_id):
        return _chat_not_found_response(str(chat_id))
    intake = pending.request
    provisional: ProvisionalChat | None = agent_manager.get_provisional_chat(str(chat_id))
    is_awaiting = provisional is not None and provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
    # Tried before the chat is looked up as an agent, so a create that lands in between is found as one.
    is_held = _hold_intake_send_for_chat_being_created(state, chat_id, intake, request_identity())
    is_agent = _agent_chat_snapshot(agent_manager, chat_id) is not None
    composer_text: str | None = None
    first_message: str | None = None
    # Section 3.6.1's outcomes: a chat being created keeps the text for its agent; a draft, or a text for a chat
    # that can neither take a message nor be launched by one, goes to the composer; a chat awaiting its first send
    # is launched with the text; an agent is sent it.
    if is_held:
        pass
    elif intake.is_draft or (not is_agent and not is_awaiting):
        composer_text = intake.message or None
    elif is_awaiting:
        first_message = intake.message or None
    elif intake.message:
        _deliver_intake_send_in_background(state, chat_id, intake, request_identity())
    else:
        # A chat that became an agent since the intake was held, with nothing to send: it is selected alone.
        pass
    response = IntakeApplyResponse(
        path=intake_path(chat_id, None),
        chat_id=str(chat_id),
        composer_text=composer_text,
        first_message=first_message,
        hint=pending.hint or None,
    )
    return model_response(response)


def _discard_pending_intake(token: str) -> Response:
    """``DELETE /api/chats/intakes/<token>``: drop a held intake unapplied (the picker was dismissed)."""
    get_state().pending_intakes.discard(token)
    return Response(status=204)


def _discover_with_filters() -> list[AgentInfo]:
    """Discover agents using the app-level filter configuration."""
    state = get_state()
    return discover_agents(
        provider_names=state.provider_names,
        include_filters=state.include_filters,
        exclude_filters=state.exclude_filters,
    )


def _list_agents_endpoint() -> Response:
    """List all mngr-managed agents, each with its chat, whether it is busy, its chat's pending background tasks, what
    kind of agent it is, and when its chat was last engaged with.

    By default a fresh discovery, under the app's agent filters: the loopback callers that wait on an
    agent's lifecycle (the evals bridge, the deployment tests) read its state from mngr itself, and see an
    agent before this app tracks it. ``?tracked=true`` answers from the agent list this app already folds from
    the observe stream instead (every agent, workers included, unfiltered), with no discovery: what
    ``system/scripts/background_tasks.py`` asks, from inside a probe that has just run ``mngr list`` itself.
    It answers 503 until that list has been read once.
    """
    agent_manager: AgentManager = get_state().agent_manager
    if request.args.get("tracked") == "true":
        if not agent_manager.is_agent_list_known():
            return _agent_list_not_known_response()
        listed = [
            (agent.id, agent.name, agent.state, agent.labels, agent.harness) for agent in agent_manager.get_agents()
        ]
    else:
        listed = [
            (agent.id, agent.name, agent.state, agent.labels, agent.harness) for agent in _discover_with_filters()
        ]
    main_chat_id = agent_manager.get_main_chat_id()
    items: list[AgentListItem] = []
    for agent_id, name, state, labels, harness in listed:
        busy = agent_manager.busy_state_of_agent(agent_id, labels)
        items.append(
            AgentListItem(
                id=agent_id,
                name=name,
                state=state,
                chat_id=busy.chat_id,
                is_busy=busy.is_busy,
                background_tasks=busy.background_tasks,
                kind=agent_kind(labels, harness),
                title=labels.get("display_name") or name,
                is_archived=bool(labels.get("archived_at")),
                is_main_chat=busy.chat_id == main_chat_id,
                last_engaged_at=agent_manager.last_engaged_at_of_chat(busy.chat_id),
            )
        )
    return model_response(AgentListResponse(agents=items))


def _list_chats_endpoint() -> Response:
    """List every chat this app lists, as the snapshots the pages see."""
    agent_manager: AgentManager = get_state().agent_manager
    if not agent_manager.is_agent_list_known():
        return _agent_list_not_known_response()
    return model_response(
        ChatListResponse(
            chats=tuple(agent_manager.get_chat_snapshots()), main_chat_id=agent_manager.get_main_chat_id()
        )
    )


def _refuse_primary_agent(agent_state_name: str, labels: dict[str, str], verb: str) -> Response | None:
    """A 400 refusing to destroy, stop, or rename the ``is_primary=true`` services agent, or None.

    That agent runs the workspace's supervised services; the frontend never offers it, so this
    is defense in depth for direct callers.
    """
    if labels.get("is_primary") != "true":
        return None
    return error_response(
        f"Refusing to {verb} agent '{agent_state_name}': it carries the is_primary=true label (services agent for this workspace)",
        400,
    )


def _destroy_chat(chat_id: str) -> Response:
    """Destroy a chat by running ``mngr destroy --force`` on every agent of it.

    A chat that is not an agent yet (its create failed, or it awaits its first send) is discarded, its seed with it;
    one still being created leaves every page at once and loses its agent as the create lands.
    """
    state = get_state()
    agent_manager: AgentManager = state.agent_manager
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        if not agent_manager.discard_provisional_chat(chat_id):
            return _chat_not_found_response(chat_id)
        return model_response(DestroyAgentResponse(status="ok"))
    refusal = _refuse_primary_agent(agent_info.name, agent_info.labels, "destroy")
    if refusal is not None:
        return refusal
    try:
        agent_manager.destroy_chat(ChatId(chat_id))
    except ChatPartlyDestroyedError as e:
        return refusal_response(
            str(e),
            500,
            user_facing_message=(
                "This chat was only partly deleted: its agent is gone, but its conversation could not be removed. "
                "If the chat comes back later, delete it again."
            ),
            kind="partly_deleted",
        )
    except AgentDestroyError as e:
        return error_response(str(e), 500)
    # Nobody is left to look at what mentioned them there (section 7.4).
    if state.mentions.clear_chat(ChatId(chat_id)):
        state.broadcaster.broadcast_mentions_updated()
    return model_response(DestroyAgentResponse(status="ok"))


def _set_launch_choice(chat_id: str) -> Response:
    """Choose the account and model a chat with no agent yet runs on: it launches on them, or, while it is being
    created, takes them as it lands. 404 for a chat that has an agent or is unknown, 400 for an account that
    cannot be bound."""
    agent_manager: AgentManager = get_state().agent_manager
    provisional = agent_manager.get_provisional_chat(chat_id)
    if provisional is None:
        return _chat_not_found_response(chat_id)
    choice = parse_request_body(SetLaunchChoiceRequest)
    try:
        agent_manager.set_launch_choice(provisional.chat_id, choice.account_id, choice.model)
    except AgentCreationError as e:
        return error_response(str(e), 400)
    return model_response(OkResponse())


def _rename_chat(chat_id: str) -> Response:
    """Rename a chat: the ``display_name`` label and the matching canonical name.

    409 while the chat converges or when the name collides with another agent's, 400 for a
    name mngr cannot take. A chat with no agent yet takes the name at once, and its agent is
    renamed as it lands.
    """
    agent_manager: AgentManager = get_state().agent_manager
    agent_info = _find_active_agent(chat_id)
    if agent_info is None and agent_manager.get_provisional_chat(chat_id) is None:
        return _chat_not_found_response(chat_id)
    if agent_info is not None:
        refusal = _refuse_primary_agent(agent_info.name, agent_info.labels, "rename")
        if refusal is not None:
            return refusal
    rename_request = parse_request_body(RenameChatRequest)
    try:
        agent_manager.rename_chat(chat_id, rename_request.title)
    except AgentNameConflictError as e:
        return model_response(RenameRefusalResponse(detail=str(e), kind=NAME_TAKEN_RENAME_REFUSAL_KIND), 409)
    except ChatConvergingError as e:
        return error_response(str(e), 409)
    except AgentRenameError as e:
        return error_response(str(e), 400)
    return model_response(RenameChatResponse(status="ok"))


def _make_main_chat(chat_id: str) -> Response:
    """Star a chat as the workspace's main chat (``main_chat.py``); 409 for one that cannot be the main chat."""
    agent_manager: AgentManager = get_state().agent_manager
    parsed = parse_chat_ref(chat_id)
    if parsed is None or not agent_manager.knows_chat(parsed):
        return _chat_not_found_response(chat_id)
    if not agent_manager.make_main_chat(parsed):
        return error_response("Only a chat you started can be the main chat", 409)
    return model_response(OkResponse())


def _stop_chat(chat_id: str) -> Response:
    """Stop a chat's agent with ``mngr stop``, the reversible counterpart to a destroy."""
    agent_manager: AgentManager = get_state().agent_manager
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    refusal = _refuse_primary_agent(agent_info.name, agent_info.labels, "stop")
    if refusal is not None:
        return refusal
    converging = _refuse_while_converging(chat_id)
    if converging is not None:
        return converging
    try:
        agent_manager.stop_chat(ChatId(chat_id))
    except ChatConvergingError as e:
        return _converging_refusal(e)
    except AgentStopError as e:
        return error_response(str(e), 500)
    return model_response(StopAgentResponse(status="ok"))


def _start_chat(chat_id: str) -> Response:
    """Ensure a chat's agent is running, for the terminal back face and the composer's warm-up of a stopped chat.

    mngr's additive start: a no-op for an already-running agent, and one that leaves a DONE agent's
    lingering session as it is, so the terminal can still show it. A send relaunches a DONE agent instead,
    which means the warm-up starts nothing for one.
    """
    agent_info = _find_active_agent(chat_id)
    if agent_info is None:
        return _chat_not_found_response(chat_id)
    converging = _refuse_while_converging(chat_id)
    if converging is not None:
        return converging
    try:
        start_agent(agent_info.name)
    except MngrError as e:
        return error_response(f"Failed to start agent '{agent_info.name}': {e}", 500)
    # The observe stream will not see the revival for minutes (no pid to watch while the
    # agent was stopped); reflect it now so the UI's liveness unblocks with the start.
    get_state().agent_manager.note_agent_alive(agent_info.id)
    return model_response(StartAgentResponse(status="ok"))


def _presence_endpoint(chat_id: str) -> Response:
    """Record one client's presence report about this chat's page (see ``presence.py``).

    Accepted for any well-formed chat id, a chat still being created included: the
    prioritizer ignores ids it does not manage, and a page that reports before its agent
    exists must not be told it is wrong.
    """
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return _chat_not_found_response(chat_id)
    report = parse_request_body(PresenceReport)
    state = get_state()
    state.agent_manager.record_presence(ChatId(chat_id), report)
    # A page of theirs looking at the chat is the person having seen what mentioned them (section 7.4).
    if report.state is PresenceState.VISIBLE and report.is_focused:
        if state.mentions.clear_for(requester_mention_keys(), ChatId(chat_id)):
            state.broadcaster.broadcast_mentions_updated()
    return model_response(OkResponse())


def _refuse_before_reading_a_recurring_chat() -> Response | None:
    """What every recurring chats' route answers before it reads its request, else None: 403 to a caller that is
    not a program inside the workspace, and 503 until mngr's agents are read, before which every chat reads as gone."""
    refusal = require_program_in_the_workspace()
    if refusal is not None:
        return refusal
    if not get_state().agent_manager.is_agent_list_known():
        return _agent_list_not_known_response()
    return None


def _invalid_recurrence_request_response(error: ChatAppError | InvalidRequestBodyError) -> Response:
    _loguru_logger.warning("{} {} cannot be read: {}", request.method, request.path, error)
    return model_response(InvalidRecurrenceResponse(outcome="invalid", detail=str(error)), 400)


def _new_recurrence_endpoint(key: str) -> Response:
    """``POST /api/recurring-chats/<key>/recurrences``: ``newRecurrence``, which starts the next recurrence of the
    key's chat, or gives a key that has none its chat; answered once the next agent has taken the opening message, or
    with why the recurrence did not start."""
    refusal = _refuse_before_reading_a_recurring_chat()
    if refusal is not None:
        return refusal
    agent_manager: AgentManager = get_state().agent_manager
    try:
        recurring_chat_key = RecurringChatKey(key)
        request_body = parse_request_body(NewRecurrenceRequest)
        call = RecurrenceCall(
            recipe=request_body.recipe,
            opening_message=request_body.opening_message,
            request_id=request_body.request_id,
            interrupt=request_body.interrupt,
            account=request_body.account,
            adopt_chat_id=request_body.adopt_chat_id,
        )
        answer = agent_manager.new_recurrence(recurring_chat_key, call)
    except (InvalidRecurringChatKeyError, InvalidRequestBodyError, InvalidRecurrenceRequestError) as e:
        return _invalid_recurrence_request_response(e)
    except (RecurrenceInterruptedError, RecurrenceNotReadyError) as e:
        return error_response(str(e), 503)
    return _recurrence_answer_response(answer)


def _current_recurrence_endpoint(key: str) -> Response:
    """``GET /api/recurring-chats/<key>``: the key's chat, and the number and the id of its current recurrence; 404
    until the key's first recurrence has started, and for a key whose chat is gone."""
    refusal = _refuse_before_reading_a_recurring_chat()
    if refusal is not None:
        return refusal
    try:
        recurring_chat_key = RecurringChatKey(key)
    except InvalidRecurringChatKeyError as e:
        return _invalid_recurrence_request_response(e)
    agent_manager: AgentManager = get_state().agent_manager
    current = agent_manager.current_recurrence(recurring_chat_key)
    if current is None:
        return error_response(f"The key {key} points at no chat that has started a recurrence", 404)
    if isinstance(current, RecurrenceRefused):
        return _recurrence_refusal_response(current)
    return model_response(current)


def _remove_recurring_chat_key_endpoint(key: str) -> Response:
    """``DELETE /api/recurring-chats/<key>``: remove the key; its chat stays, as an ordinary chat. 200 whether or not
    the key had an entry."""
    refusal = _refuse_before_reading_a_recurring_chat()
    if refusal is not None:
        return refusal
    try:
        recurring_chat_key = RecurringChatKey(key)
    except InvalidRecurringChatKeyError as e:
        return _invalid_recurrence_request_response(e)
    agent_manager: AgentManager = get_state().agent_manager
    refused = agent_manager.remove_recurring_chat_key(recurring_chat_key)
    if refused is not None:
        return _recurrence_refusal_response(refused)
    return model_response(RecurringChatKeyRemoved())


def _recurrence_answer_response(answer: RecurrenceAnswer) -> Response:
    """A call's answer as the route gives it."""
    match answer:
        case RecurrenceStarted(answer=started):
            return model_response(
                StartedRecurrenceResponse(
                    outcome=started.outcome,
                    chat_id=answer.chat_id,
                    agent_id=started.agent_id,
                    recurrence=started.recurrence,
                    recurrence_id=answer.recurrence_id,
                    is_chat_created=started.is_chat_created,
                    is_busy_replaced=started.is_busy_replaced,
                    opening_event_id=started.opening_event_id,
                    name=answer.name,
                    display_name=answer.display_name,
                )
            )
        case RecurrenceRefused():
            return _recurrence_refusal_response(answer)
        case RecurrenceFailed(answer=failed):
            return model_response(failed, 502)
        case _ as unreachable:
            assert_never(unreachable)


def _recurrence_refusal_response(refusal: RecurrenceRefused) -> Response:
    return model_response(
        RefusedRecurrenceResponse(outcome=RecurrenceOutcome.REFUSED, reason=refusal.reason, detail=refusal.detail),
        409,
    )


def _watchers_endpoint(chat_id: str) -> Response:
    """The page instances watching this chat now, for the notify script inside the workspace (loopback only)."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return _chat_not_found_response(chat_id)
    agent_manager: AgentManager = get_state().agent_manager
    return model_response(ChatWatchersResponse(watched_by=tuple(agent_manager.chat_watchers(ChatId(chat_id)))))


def _notification_endpoint(chat_id: str) -> Response:
    """The notification the chat just sent the user, from the notify script inside the workspace (loopback only):
    raised as a bubble over the agent's tray entry (the multiplayer spec, section 6.5), so everyone in the
    workspace who is not looking at the chat sees it."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return _chat_not_found_response(chat_id)
    notification = parse_request_body(ChatNotificationRequest)
    state = get_state()
    snapshot = state.agent_manager.get_chat_snapshot(chat_id)
    if snapshot is None:
        return _chat_not_found_response(chat_id)
    if state.tray_feed is not None:
        text = notification.message if not notification.title else f"{notification.title}: {notification.message}"
        state.tray_feed.post_bubble(
            WORKSPACE_AGENT_PARTICIPANT_KEY,
            snapshot.chat_id,
            snapshot.title,
            text,
            uuid4().hex,
            (),
            BubbleKind.NOTIFICATION,
        )
    return model_response(OkResponse())


# The terminal app's registered name: the chat's terminal back face is served from its origin.
_TERMINAL_APP_NAME: Final[AppName] = AppName("terminal")
# The origin ttyd itself is served from since the terminal split into a wrapper and a pty
# (desktop-interface plan section 9.2); the chat's terminal back face attaches through it.
_TERMINAL_PTY_APP_NAME: Final[AppName] = AppName("terminal-pty")


def _terminal_origin_label() -> str:
    """The origin label the chat's terminal back face attaches through: the pty's, else the terminal's, else "".

    The terminal row stands in for a workspace whose pty has not registered yet (one that has
    not restarted onto the split), where ttyd is still the terminal origin itself.
    """
    pty_label = read_origin_label(registry_path(), _TERMINAL_PTY_APP_NAME)
    if pty_label != "":
        return pty_label
    return read_origin_label(registry_path(), _TERMINAL_APP_NAME)


def _inject_workspace_meta_tags(html_content: str, root_path: str) -> str:
    """The meta tags every document of this origin carries: the base path, the hostname, the primary agent's id, and the terminal's origin label."""
    with_base_path = inject_base_path_meta_tag(html_content, root_path)
    with_hostname = inject_hostname_meta_tag(with_base_path)
    with_primary_agent = inject_primary_agent_id_meta_tag(with_hostname)
    return inject_terminal_label_meta_tag(with_primary_agent, _terminal_origin_label())


def _root_document() -> Response:
    """Serve the chat root: the chat list beside an inner frame of the selected chat (``/?chat=<id>``), with a
    pending intake to apply when the URL carries ``intake=<token>``.

    The page reads its selection off its own URL; the document carries the meta tags a chat page
    does minus a chat identity.
    """
    document_path = get_state().static_directory / ROOT_DOCUMENT_FILENAME
    if not document_path.exists():
        _loguru_logger.warning("Served the chat not-built placeholder: no chat root bundle at {}", document_path)
        return _chat_not_built_page()
    root_path = (request.script_root or "").rstrip("/")
    html_content = _inject_workspace_meta_tags(document_path.read_text(), root_path)
    return document_response(html_content, is_frontend_built=True)


def _chat_document(key: str) -> Response:
    """Serve the chat page for a key: a chat id, or ``<chat-id>.<agent-id>.<session-id>`` for a subagent view."""
    subagent = parse_subagent_key(key)
    if subagent is not None:
        chat_id, agent_id, session_id = subagent.chat_id, subagent.agent_id, subagent.session_id
    elif AGENT_ID_PATTERN.fullmatch(key):
        chat_id, agent_id, session_id = key, "", ""
    else:
        return _not_part_of_chat_page()
    document_path = get_state().static_directory / CHAT_DOCUMENT_FILENAME
    if not document_path.exists():
        _loguru_logger.warning("Served the chat not-built placeholder: no chat bundle at {}", document_path)
        return _chat_not_built_page()
    config: Config = get_state().config
    root_path = (request.script_root or "").rstrip("/")
    with_workspace_tags = _inject_workspace_meta_tags(document_path.read_text(), root_path)
    with_identity = inject_chat_identity_meta_tags(with_workspace_tags, chat_id, agent_id, session_id)
    agent_manager = get_state().agent_manager
    # The kind as the chat app lists the chat now; a chat it does not list yet (one still being created) is an
    # agent's until the list says otherwise.
    snapshot = agent_manager.get_chat_snapshot(chat_id)
    kind = snapshot.kind if snapshot is not None else ChatKind.AGENT
    with_kind = inject_chat_kind_meta_tag(with_identity, kind.value)
    html_content = inject_chat_welcome_meta_tag(with_kind, agent_manager.is_welcome_unanswered(ChatId(chat_id)))
    if config.javascript_plugin_basenames:
        html_content = inject_plugin_script_tags(html_content, config.javascript_plugin_basenames, root_path)
    return document_response(html_content, is_frontend_built=True)


def _serve_file_or_document(path: str) -> Response:
    """Serve an agent-authored file by its absolute on-disk path, else the chat page for a one-segment key.

    A chat page's markdown names files by their absolute path (``/home/user/...``), which the
    browser resolves against this origin; ``try_serve_file`` answers those (an image inline, or
    as a download when asked for with ``?download``; any other existing file as a download). A
    single path segment that is no file is a chat page's key; anything else is not found.
    """
    file_response = try_serve_file(path, is_download="download" in request.args)
    if file_response is not None:
        return file_response
    if path.startswith("api/"):
        return error_response(f"Nothing is served at '/{path}'", 404)
    if "/" in path:
        return _not_part_of_chat_page()
    return _chat_document(path)


def _favicon() -> Response:
    """The page's icon."""
    favicon_path = get_state().static_directory / "favicon.ico"
    if favicon_path.exists():
        return send_file(favicon_path, mimetype="image/x-icon")
    return Response(status=404)


def _serve_asset(filename: str) -> Response:
    """The chat page's built bundle (``static/assets/``), by the hashed name the document links; one named from its
    content is cached for good, so a load (a phone over a slow link above all) does not ask for it again."""
    assets_directory = get_state().static_directory / "assets"
    # A missing asset is a plain 404 rather than the HTML error page ``send_from_directory``
    # would raise. Existence and safety are both left to ``send_from_directory``: ``filename``
    # arrives with any ``..`` segments intact, so joining it onto the directory ourselves would
    # stat paths outside it -- an existence oracle for the whole filesystem.
    try:
        return send_built_asset(assets_directory, filename)
    except NotFound:
        return Response(status=404)


def _health_endpoint() -> Response:
    """The probe route (contracts.md section 5): alive, whether the built chat page is being served,
    and whether agent lifecycle events are reaching this instance.

    ``status`` stays ``ok`` whatever the stream says: the update apply's pre-flight boot polls
    this route on a chat that follows nothing, and the instances API is what says the app is
    usable. ``agent_events`` is for whoever has to tell a frozen agent view from a quiet one.
    """
    state = get_state()
    is_frontend_built = (state.static_directory / CHAT_DOCUMENT_FILENAME).exists()
    return model_response(
        HealthResponse(
            status="ok",
            is_frontend_built=is_frontend_built,
            agent_events=state.agent_manager.get_agent_events_status(),
        )
    )


def _serve_static_file(basename: str) -> Response:
    """Serve one of the configured JavaScript plugins or static files by basename."""
    config: Config = get_state().config
    file_path_string = config.static_file_basename_to_path.get(basename)
    if file_path_string is None:
        return error_response(f"Static file '{basename}' not found", 404)
    file_path = Path(file_path_string)
    if not file_path.is_file():
        return error_response(f"Static file not found on disk: {file_path}", 404)
    return send_file(file_path)


def _ws_endpoint(websocket: Any) -> None:
    """The chat pages' socket: the chat snapshots and the provisional-chat events, as the manager broadcasts them."""
    _run_ws_broadcast_loop(websocket=websocket, agent_manager=get_state().agent_manager)


def _run_ws_broadcast_loop(websocket: Any, agent_manager: AgentManager) -> None:
    """Stream the broadcaster's messages to ``websocket`` until the page disconnects.

    Each connection owns its own thread (flask-sock + the threaded WSGI server), so this loop
    blocks on the per-client queue and forwards messages. flask-sock's keepalive closes a
    half-dead peer, surfacing as ``ConnectionClosed`` from ``send``; the broadcaster can also
    evict a hopelessly-behind client by pushing the shutdown sentinel (``None``).
    """
    ws_broadcaster = agent_manager.broadcaster
    client_queue = ws_broadcaster.register()
    _loguru_logger.info("WS /api/ws connection opened (conn {})", id(client_queue))
    disconnect_reason = "handler exited"
    try:
        # The connect-time replay: every provisional chat this process holds, the chats deleted lately with the
        # messages dropped with them (a page whose socket was down then puts its own back), then the chat list.
        # A discard comes after the records, so one read between the two drops the record it follows. The list
        # comes last on purpose -- it is how a page knows the replay is over, so a record it still holds that
        # this process did not replay (a create the previous process was running) can be dropped rather than
        # waited on forever. Before the first read of the agent list there is no list to send: an empty one
        # would tell the page every chat is gone, so the page waits for the push that follows that read instead.
        replay = agent_manager.get_connect_replay()
        for provisional in replay.provisional_chats:
            websocket.send(json.dumps(provisional_chat_created_message(provisional)))
        for discarded in replay.discarded_chats:
            websocket.send(
                json.dumps(provisional_chat_completed_message(discarded.chat_id, False, None, discarded.held_sends))
            )
        if agent_manager.is_agent_list_known():
            websocket.send(
                json.dumps(
                    chats_updated_message(
                        agent_manager.get_chat_snapshots(),
                        agent_manager.get_main_chat_id(),
                        agent_manager.get_first_conversation_state(),
                    )
                )
            )
        shutdown = False
        while not shutdown:
            # The pages send nothing; anything that arrives is drained and ignored.
            while websocket.receive(timeout=0) is not None:
                pass
            try:
                message = client_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if message is None:
                shutdown = True
                disconnect_reason = "shutdown sentinel (evicted by broadcaster or server shutdown)"
            else:
                websocket.send(message)
    except ConnectionClosed:
        disconnect_reason = "connection closed"
    finally:
        _loguru_logger.info("WS /api/ws connection closed (conn {}, reason: {})", id(client_queue), disconnect_reason)
        ws_broadcaster.unregister(client_queue)


# Every per-chat route, as ``(suffix, view, methods)``, served at ``/api/chats/<chat_id>/<suffix>``.
_PER_CHAT_ROUTES: Final[tuple[tuple[str, Callable[..., Response], tuple[str, ...]], ...]] = (
    ("destroy", _destroy_chat, ("POST",)),
    ("rename", _rename_chat, ("POST",)),
    ("launch-choice", _set_launch_choice, ("POST",)),
    ("make-main", _make_main_chat, ("POST",)),
    ("start", _start_chat, ("POST",)),
    ("stop", _stop_chat, ("POST",)),
    ("events", _get_events, ("GET",)),
    ("events/<event_id>/detail", _get_event_detail, ("GET",)),
    ("events/<event_id>/images/<int:index>", _get_event_image, ("GET",)),
    ("stream", _stream_events, ("GET",)),
    ("message", _send_message_endpoint, ("POST",)),
    ("presence", _presence_endpoint, ("POST",)),
    ("watchers", _watchers_endpoint, ("GET",)),
    ("notification", _notification_endpoint, ("POST",)),
    ("model", _set_model_choice_endpoint, ("POST",)),
    ("model-options", _get_model_options_endpoint, ("GET",)),
    ("powered-by", _get_powered_by_endpoint, ("GET",)),
    ("suggestions", _get_suggestions_endpoint, ("GET",)),
    ("interrupt", _interrupt_agent_endpoint, ("POST",)),
    ("flush-queue", _flush_queue_endpoint, ("POST",)),
    ("shoulder-tap-atomic", _shoulder_tap_atomic_endpoint, ("POST",)),
    ("drain-to-composer", _drain_to_composer_endpoint, ("POST",)),
    ("screen", _get_screen_capture, ("GET",)),
    ("handoff", _switch_chat_endpoint, ("POST",)),
    ("handoff/cancel", _cancel_handoff_endpoint, ("POST",)),
    ("handoff/retry", _retry_handoff_endpoint, ("POST",)),
    ("limit-retry", _arm_limit_retry_endpoint, ("PUT",)),
    ("limit-retry", _disarm_limit_retry_endpoint, ("DELETE",)),
)


def _add_chat_route(
    application: Flask, suffix: str, view_func: Callable[..., Response], methods: tuple[str, ...]
) -> None:
    application.add_url_rule(f"/api/chats/<chat_id>/{suffix}", view_func=view_func, methods=list(methods))


APP_DISPLAY_NAME: Final[str] = "Chat"
APP_DESCRIPTION: Final[str] = (
    "The chats with the workspace's agents: one page per chat, where messages are sent and an agent's work is followed."
)


# The 409 every verb but destroy and message answers while the chat converges (spec 4.4).
_CONVERGING: Final[AlternateResponse] = AlternateResponse(status=409, model=ConvergingResponse)
# What the send path refuses with, on every route that sends: a declined send (409) or a failed one (500).
_SEND_FAILURES: Final[tuple[AlternateResponse, ...]] = (
    AlternateResponse(status=409, model=SendFailureResponse),
    AlternateResponse(status=500, model=SendFailureResponse),
)
# A create refused for its account (nothing signed in, or a signed-out account named), with the refusal's kind.
_CREATE_REFUSAL: Final[AlternateResponse] = AlternateResponse(status=400, model=SendFailureResponse)

# What the recurring chats' routes refuse with, and answer a request they cannot read with.
_RECURRENCE_REFUSED: Final[AlternateResponse] = AlternateResponse(status=409, model=RefusedRecurrenceResponse)
_RECURRENCE_INVALID: Final[AlternateResponse] = AlternateResponse(status=400, model=InvalidRecurrenceResponse)

# The events exchange JSON but are schemaless: their shape is the harness's, not a model's.
_LOOSE_EVENTS_REASON: Final[str] = (
    "Loosely shaped harness events the chat page consumes; their shape is the harness's, not a model's"
)
_ROUTE_TABLE: Final[RouteTable] = {
    ("GET", "/"): SchemalessRoute(reason="The chat root page"),
    ("GET", "/favicon.ico"): SchemalessRoute(reason="The page's icon"),
    ("GET", APP_CONTRACT_ROUTE): SchemalessRoute(
        reason="The shell's built app contract module, for the pages this app writes whole"
    ),
    ("GET", PAGE_KIT_STYLESHEET_ROUTE): SchemalessRoute(
        reason="The page kit's stylesheet, a CSS file, for the pages this app writes whole"
    ),
    ("GET", "/assets/{filename}"): SchemalessRoute(reason="The chat page's built bundle"),
    ("GET", "/plugins/{basename}"): SchemalessRoute(reason="A configured JavaScript plugin or static file"),
    ("GET", "/{path}"): SchemalessRoute(reason="An agent-authored file by its absolute path, or a chat's page"),
    ("GET", "/api/ws"): SchemalessRoute(reason="The chat pages' WebSocket"),
    ("GET", "/api/health"): RouteModels(response_model=HealthResponse),
    ("GET", "/api/harnesses"): RouteModels(response_model=HarnessCatalogsResponse),
    ("GET", "/api/agents"): RouteModels(response_model=AgentListResponse),
    ("GET", "/api/chats"): RouteModels(response_model=ChatListResponse),
    ("GET", "/api/me"): RouteModels(response_model=MeResponse),
    ("GET", "/api/participants"): RouteModels(response_model=ParticipantsResponse),
    ("GET", "/api/participants/{key}/picture"): SchemalessRoute(reason="A participant's picture, an image"),
    ("POST", "/api/chats/create"): RouteModels(
        request_model=CreateChatRequest,
        response_model=CreateChatResponse,
        success_status=201,
        alternate_responses=(_CREATE_REFUSAL,),
    ),
    ("POST", "/api/chats/first-chat-handover"): RouteModels(
        request_model=FirstChatHandover, response_model=FirstChatHandoverResponse
    ),
    ("POST", "/api/chats/awaiting"): RouteModels(response_model=CreateChatResponse),
    ("POST", "/api/chats/intake"): RouteModels(
        request_model=IntakeRequest,
        response_model=IntakeResponse,
        alternate_responses=(
            AlternateResponse(status=409, model=IntakeRefusalResponse),
            AlternateResponse(status=500, model=IntakeRefusalResponse),
            AlternateResponse(status=503, model=IntakeRefusalResponse),
            _CREATE_REFUSAL,
        ),
    ),
    ("GET", "/api/chats/intakes/{token}"): RouteModels(response_model=PendingIntakeView),
    ("POST", "/api/chats/intakes/{token}/apply"): RouteModels(
        request_model=IntakeApplyRequest, response_model=IntakeApplyResponse, alternate_responses=_SEND_FAILURES
    ),
    ("DELETE", "/api/chats/intakes/{token}"): RouteModels(success_status=204),
    ("POST", "/api/uploads"): RouteModels(response_model=AttachmentUploadResponse, success_status=201),
    ("GET", "/api/uploads/{relative_path}"): SchemalessRoute(reason="The stored attachment itself"),
    ("DELETE", "/api/uploads/{relative_path}"): RouteModels(response_model=OkResponse),
    ("POST", "/api/chats/{chat_id}/uploads"): RouteModels(response_model=AttachmentUploadResponse, success_status=201),
    ("GET", "/api/chats/{chat_id}/uploads/{relative_path}"): SchemalessRoute(reason="The stored attachment itself"),
    ("DELETE", "/api/chats/{chat_id}/uploads/{relative_path}"): RouteModels(response_model=OkResponse),
    ("GET", "/api/settings"): RouteModels(response_model=ChatSettingsResponse),
    ("PUT", "/api/settings"): RouteModels(request_model=ChatSettings, response_model=ChatSettingsResponse),
    ("GET", "/api/settings/suggestions"): RouteModels(response_model=ChatSettingsResponse),
    ("PUT", "/api/settings/suggestions"): RouteModels(
        request_model=SuggestionSettingsUpdate, response_model=ChatSettingsResponse
    ),
    ("GET", "/api/suggestions/new-chat"): RouteModels(response_model=NewChatSuggestionsResponse),
    ("POST", "/api/chats/{chat_id}/destroy"): RouteModels(response_model=DestroyAgentResponse),
    ("GET", "/api/recurring-chats/{key}"): RouteModels(
        response_model=CurrentRecurrence, alternate_responses=(_RECURRENCE_REFUSED, _RECURRENCE_INVALID)
    ),
    ("DELETE", "/api/recurring-chats/{key}"): RouteModels(
        response_model=RecurringChatKeyRemoved, alternate_responses=(_RECURRENCE_REFUSED, _RECURRENCE_INVALID)
    ),
    ("POST", "/api/recurring-chats/{key}/recurrences"): RouteModels(
        request_model=NewRecurrenceRequest,
        response_model=StartedRecurrenceResponse,
        alternate_responses=(
            _RECURRENCE_REFUSED,
            AlternateResponse(status=502, model=FailedRecurrenceAnswer),
            _RECURRENCE_INVALID,
        ),
    ),
    ("POST", "/api/chats/{chat_id}/rename"): RouteModels(
        request_model=RenameChatRequest,
        response_model=RenameChatResponse,
        alternate_responses=(AlternateResponse(status=409, model=RenameRefusalResponse),),
    ),
    ("POST", "/api/chats/{chat_id}/launch-choice"): RouteModels(
        request_model=SetLaunchChoiceRequest, response_model=OkResponse
    ),
    ("POST", "/api/chats/{chat_id}/make-main"): RouteModels(response_model=OkResponse),
    ("POST", "/api/chats/{chat_id}/start"): RouteModels(
        response_model=StartAgentResponse, alternate_responses=(_CONVERGING,)
    ),
    ("POST", "/api/chats/{chat_id}/stop"): RouteModels(
        response_model=StopAgentResponse, alternate_responses=(_CONVERGING,)
    ),
    ("GET", "/api/chats/{chat_id}/events"): SchemalessRoute(reason=_LOOSE_EVENTS_REASON),
    ("GET", "/api/chats/{chat_id}/events/{event_id}/detail"): SchemalessRoute(
        reason="One event's deferred payloads (tool input, tool output, thinking), shaped by the harness"
    ),
    ("GET", "/api/chats/{chat_id}/events/{event_id}/images/{index}"): SchemalessRoute(
        reason="One image of a tool result's output, as image bytes"
    ),
    ("GET", "/api/chats/{chat_id}/stream"): SchemalessRoute(reason="A server-sent event stream of the chat's events"),
    ("POST", "/api/chats/{chat_id}/message"): RouteModels(
        request_model=SendMessageRequest,
        response_model=SendMessageResponse,
        alternate_responses=(AlternateResponse(status=202, model=HeldSendResponse), *_SEND_FAILURES),
    ),
    ("POST", "/api/chats/{chat_id}/presence"): RouteModels(request_model=PresenceReport, response_model=OkResponse),
    ("GET", "/api/chats/{chat_id}/watchers"): RouteModels(response_model=ChatWatchersResponse),
    ("POST", "/api/chats/{chat_id}/notification"): RouteModels(
        request_model=ChatNotificationRequest, response_model=OkResponse
    ),
    ("POST", "/api/chats/{chat_id}/model"): RouteModels(
        request_model=SetModelChoiceRequest, response_model=SendMessageResponse, alternate_responses=(_CONVERGING,)
    ),
    ("GET", "/api/chats/{chat_id}/model-options"): RouteModels(response_model=ModelOptionsResponse),
    ("GET", "/api/chats/{chat_id}/powered-by"): RouteModels(response_model=PoweredByResponse),
    ("GET", "/api/chats/{chat_id}/suggestions"): RouteModels(response_model=ChatSuggestionsResponse),
    # The view reads the body itself: the stop button posts none.
    ("POST", "/api/chats/{chat_id}/interrupt"): RouteModels(
        request_model=InterruptAgentRequest,
        response_model=InterruptAgentResponse,
        alternate_responses=(
            _CONVERGING,
            AlternateResponse(status=409, model=InterruptBusyResponse),
            # ``keep_queue`` answers as the flush does.
            AlternateResponse(status=200, model=SendMessageResponse),
            AlternateResponse(status=200, model=AgentFilesInterruptResponse),
            AlternateResponse(status=500, model=SendFailureResponse),
        ),
        is_body_parsed_by_view=True,
    ),
    ("POST", "/api/chats/{chat_id}/flush-queue"): RouteModels(
        response_model=SendMessageResponse,
        alternate_responses=(_CONVERGING, AlternateResponse(status=500, model=SendFailureResponse)),
    ),
    ("POST", "/api/chats/{chat_id}/shoulder-tap-atomic"): RouteModels(
        response_model=ShoulderTapAtomicResponse, alternate_responses=(_CONVERGING,)
    ),
    ("POST", "/api/chats/{chat_id}/drain-to-composer"): RouteModels(
        response_model=DrainToComposerResponse, alternate_responses=(_CONVERGING,)
    ),
    ("GET", "/api/chats/{chat_id}/screen"): RouteModels(response_model=ScreenCaptureResponse),
    ("POST", "/api/chats/{chat_id}/handoff"): RouteModels(
        request_model=SwitchChatRequest,
        response_model=SwitchChatResponse,
        success_status=202,
        alternate_responses=(_CONVERGING,),
    ),
    ("POST", "/api/chats/{chat_id}/handoff/cancel"): RouteModels(response_model=HandoffCancelResponse),
    ("POST", "/api/chats/{chat_id}/handoff/retry"): RouteModels(
        request_model=HandoffRetryRequest, response_model=HandoffRetryResponse, success_status=202
    ),
    ("PUT", "/api/chats/{chat_id}/limit-retry"): RouteModels(
        request_model=LimitRetryRequest,
        response_model=LimitRetryResponse,
        alternate_responses=(AlternateResponse(status=409, model=ErrorResponse),),
    ),
    ("DELETE", "/api/chats/{chat_id}/limit-retry"): RouteModels(response_model=OkResponse),
    ("GET", "/api/chats/{chat_id}/fast-mode"): RouteModels(response_model=FastModeStateResponse),
    ("PUT", "/api/chats/{chat_id}/fast-mode"): RouteModels(
        request_model=ChatFastModeState, response_model=FastModeStateResponse
    ),
    ("GET", "/api/chats/{chat_id}/autocompact"): RouteModels(response_model=AutocompactStateResponse),
    ("PUT", "/api/chats/{chat_id}/autocompact"): RouteModels(
        request_model=ChatAutocompactState, response_model=AutocompactStateResponse
    ),
    ("GET", "/api/chats/{chat_id}/agents/{agent_id}/subagents/{subagent_session_id}/events"): SchemalessRoute(
        reason=_LOOSE_EVENTS_REASON
    ),
    ("GET", "/api/chats/{chat_id}/agents/{agent_id}/subagents/{subagent_session_id}/stream"): SchemalessRoute(
        reason="A server-sent event stream of one subagent session's events"
    ),
}
ROUTE_TABLE: Final[RouteTable] = merge_route_tables(
    _ROUTE_TABLE,
    auth_endpoints.ROUTE_TABLE,
    accounts_endpoints.ROUTE_TABLE,
    latchkey_endpoints.ROUTE_TABLE,
    focus_chat.ROUTE_TABLE,
    new_chat_pointer.ROUTE_TABLE,
    keybindings_endpoints.ROUTE_TABLE,
    secret_requests_endpoints.ROUTE_TABLE,
    cloud_connections_endpoints.ROUTE_TABLE,
    mentions_endpoints.ROUTE_TABLE,
    memory_endpoints.ROUTE_TABLE,
    THEME_STATIC_ROUTE_TABLE,
)


def _send_room_mention(chat_id: ChatId, delivered: str, message_id: str) -> str | None:
    """Deliver a room's mention to an agent chat through the ordinary send path; the refusal's detail, or None. A
    person's message, so a chat whose account was signed out refuses it as it does the message route's."""
    accepted = _send_to_chat(
        get_state(),
        chat_id,
        SendMessageRequest(message=delivered, message_id=message_id),
        message_id,
        is_refused_on_signed_out_account=True,
        delivered_text=delivered,
        is_sent_by_owner=None,
    )
    return accepted.answer.detail if isinstance(accepted, _SendRefused) else None


def create_application(state: ChatAppState) -> Flask:
    """Assemble the chat app around an already-built ``ChatAppState``.

    A pure assembler: routes and error handling only, nothing started, and no collaborators built but the theme
    route's own catalog cache, which reads nothing until a page asks for a theme.
    """
    # No static folder: Flask would otherwise add a /static/<path> route beside the document route.
    application = Flask(__name__, static_folder=None)
    install_request_guard(application, exempt_rules=frozenset())
    attach_state(application, state)
    # A message's markdown embeds images from anywhere, and passes raw HTML through the sanitizer,
    # whose default tag list admits <video> and <audio> as it does <img>; the sanitizer decides
    # which tags render, and these two directives admit exactly what it renders. The composer's
    # dictation runs its speech models in the page (the workspace-voice-input spec in the mngr
    # repository, D7): compiling their WebAssembly needs 'wasm-unsafe-eval', which admits nothing
    # but WebAssembly, and the model files come straight from Hugging Face, whose downloads
    # redirect to its regional CDN hosts under hf.co; scripts still load only from the chat's origin.
    attach_document_policy(
        application,
        {
            "script-src": "'self' 'wasm-unsafe-eval'",
            "connect-src": "'self' https://huggingface.co https://*.hf.co",
            "img-src": "* data: blob:",
            "media-src": "* data: blob:",
        },
    )
    # The handoff borrows the watchers and the send path from here; wired where the routes
    # are, so a manager built by a test that never assembles the app refuses to hand off.
    state.agent_manager.set_handoff_capabilities(_build_handoff_capabilities(state))
    state.agent_manager.set_pending_secret_request_ids_reader(
        lambda chat_id: tuple(request.request_id for request in state.secret_requests.pending_requests(str(chat_id)))
    )
    application.register_error_handler(Exception, handle_unhandled_exception)
    application.register_error_handler(ChatAppError, answer_chat_app_error)
    sock = build_sock(application)

    application.add_url_rule("/", view_func=_root_document, methods=["GET"])
    application.add_url_rule("/favicon.ico", view_func=_favicon, methods=["GET"])
    application.add_url_rule("/assets/<path:filename>", view_func=_serve_asset, methods=["GET"])
    application.add_url_rule("/api/health", view_func=_health_endpoint, methods=["GET"])
    application.add_url_rule(APP_CONTRACT_ROUTE, view_func=_serve_app_contract, methods=["GET"])
    application.add_url_rule(PAGE_KIT_STYLESHEET_ROUTE, view_func=_serve_page_kit_stylesheet, methods=["GET"])
    register_api_schema_route(
        application,
        DEFAULT_API_SCHEMA_PATH,
        title=APP_DISPLAY_NAME,
        description=APP_DESCRIPTION,
        route_table=ROUTE_TABLE,
    )
    sock.route("/api/ws")(_ws_endpoint)
    application.add_url_rule("/plugins/<basename>", view_func=_serve_static_file, methods=["GET"])
    register_workspace_theme_route(application)
    application.add_url_rule("/api/agents", view_func=_list_agents_endpoint, methods=["GET"])
    application.add_url_rule("/api/chats", view_func=_list_chats_endpoint, methods=["GET"])
    application.add_url_rule("/api/me", view_func=_me_endpoint, methods=["GET"])
    application.add_url_rule("/api/participants", view_func=_participants_endpoint, methods=["GET"])
    application.add_url_rule(PARTICIPANT_PICTURE_ROUTE, view_func=_participant_picture_endpoint, methods=["GET"])
    application.add_url_rule("/api/chats/create", view_func=_create_chat, methods=["POST"])
    application.add_url_rule("/api/chats/first-chat-handover", view_func=_hand_over_to_first_chat, methods=["POST"])
    application.add_url_rule("/api/chats/awaiting", view_func=_awaiting_chat_for_empty_list, methods=["POST"])
    application.add_url_rule("/api/chats/intake", view_func=_intake_chat, methods=["POST"])
    application.add_url_rule("/api/chats/intakes/<token>", view_func=_get_pending_intake, methods=["GET"])
    application.add_url_rule("/api/chats/intakes/<token>/apply", view_func=_apply_pending_intake, methods=["POST"])
    application.add_url_rule(
        "/api/chats/intakes/<token>",
        view_func=_discard_pending_intake,
        methods=["DELETE"],
        endpoint="_discard_pending_intake",
    )
    application.add_url_rule("/api/chats/<chat_id>/fast-mode", view_func=_get_fast_mode_endpoint, methods=["GET"])
    application.add_url_rule(
        "/api/chats/<chat_id>/fast-mode",
        view_func=_put_fast_mode_endpoint,
        methods=["PUT"],
        endpoint="_put_fast_mode_endpoint",
    )
    application.add_url_rule("/api/chats/<chat_id>/autocompact", view_func=_get_autocompact_endpoint, methods=["GET"])
    application.add_url_rule(
        "/api/chats/<chat_id>/autocompact",
        view_func=_put_autocompact_endpoint,
        methods=["PUT"],
        endpoint="_put_autocompact_endpoint",
    )
    application.add_url_rule("/api/settings", view_func=_get_settings_endpoint, methods=["GET"])
    application.add_url_rule(
        "/api/settings", view_func=_put_settings_endpoint, methods=["PUT"], endpoint="_put_settings_endpoint"
    )
    application.add_url_rule("/api/settings/suggestions", view_func=_get_suggestion_settings_endpoint, methods=["GET"])
    application.add_url_rule("/api/settings/suggestions", view_func=_put_suggestion_settings_endpoint, methods=["PUT"])
    application.add_url_rule(
        "/api/suggestions/new-chat", view_func=_get_new_chat_suggestions_endpoint, methods=["GET"]
    )
    application.add_url_rule("/api/harnesses", view_func=_get_harnesses_endpoint, methods=["GET"])
    application.add_url_rule("/api/uploads", view_func=_upload_attachment, methods=["POST"])
    application.add_url_rule("/api/uploads/<path:relative_path>", view_func=_serve_attachment, methods=["GET"])
    application.add_url_rule(
        "/api/uploads/<path:relative_path>",
        view_func=_delete_attachment,
        methods=["DELETE"],
        endpoint="_delete_attachment",
    )
    application.add_url_rule("/api/chats/<chat_id>/uploads", view_func=_upload_chat_attachment, methods=["POST"])
    application.add_url_rule(
        "/api/chats/<chat_id>/uploads/<path:relative_path>", view_func=_serve_chat_attachment, methods=["GET"]
    )
    application.add_url_rule(
        "/api/chats/<chat_id>/uploads/<path:relative_path>",
        view_func=_delete_chat_attachment,
        methods=["DELETE"],
        endpoint="_delete_chat_attachment",
    )
    for suffix, view_func, methods in _PER_CHAT_ROUTES:
        _add_chat_route(application, suffix, view_func, methods)
    application.add_url_rule(
        "/api/recurring-chats/<key>/recurrences", view_func=_new_recurrence_endpoint, methods=["POST"]
    )
    application.add_url_rule("/api/recurring-chats/<key>", view_func=_current_recurrence_endpoint, methods=["GET"])
    application.add_url_rule(
        "/api/recurring-chats/<key>",
        view_func=_remove_recurring_chat_key_endpoint,
        methods=["DELETE"],
        endpoint="_remove_recurring_chat_key_endpoint",
    )
    application.add_url_rule(
        "/api/chats/<chat_id>/agents/<agent_id>/subagents/<subagent_session_id>/events",
        view_func=_get_subagent_events,
        methods=["GET"],
    )
    application.add_url_rule(
        "/api/chats/<chat_id>/agents/<agent_id>/subagents/<subagent_session_id>/stream",
        view_func=_stream_subagent_events,
        methods=["GET"],
    )
    auth_endpoints.register_routes(application)
    accounts_endpoints.register_routes(application)
    latchkey_endpoints.register_routes(application)
    focus_chat.register_routes(application)
    new_chat_pointer.register_routes(application)
    keybindings_endpoints.register_routes(application)
    state.secret_request_bridge = _ServerSecretRequestBridge()
    secret_requests_endpoints.register_routes(application)
    state.cloud_connections_bridge = _ServerCloudConnectionsBridge()
    cloud_connections_endpoints.register_routes(application)
    state.mention_handler = MentionHandler(
        agent_manager=state.agent_manager,
        roster=state.roster,
        mentions=state.mentions,
        authors=state.authors,
        deliverer=BackgroundMentionDeliverer(send=_send_room_mention),
        on_pending_changed=state.broadcaster.broadcast_mentions_updated,
    )
    mentions_endpoints.register_routes(application)
    memory_endpoints.register_routes(application, state)

    application.add_url_rule("/<path:path>", view_func=_serve_file_or_document, methods=["GET"])

    return application
