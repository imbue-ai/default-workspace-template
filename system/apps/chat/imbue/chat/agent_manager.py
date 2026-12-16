import os
import shlex
import threading
import time
from collections.abc import Callable
from collections.abc import Collection
from collections.abc import Generator
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED
from concurrent.futures import Future
from concurrent.futures import wait
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Final
from typing import Self
from typing import TypeVar
from typing import assert_never
from uuid import uuid4

from chat_background_tasks.markers import TaskSource
from latchkey_access.gateway import GatewayAccess
from loguru import logger as _loguru_logger
from onboarding_activity.markers import Marker
from oom_priority.bands import set_oom_score_adj
from oom_priority.registry import live_pids_by_agent_id
from pydantic import Field
from workspace_layout.client import DisconnectedShell
from workspace_layout.primitives import FirstChatSuggestionId
from workspace_layout.primitives import ParticipantKey

from imbue.chat.account_billing import billing_of_account
from imbue.chat.account_labels import ACCOUNT_LABEL_KEY
from imbue.chat.account_labels import account_id_of
from imbue.chat.accounts import Account
from imbue.chat.accounts import AccountError
from imbue.chat.accounts import AccountSignedOutError
from imbue.chat.accounts import NoAccountsError
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import account_label_for
from imbue.chat.accounts import choose_default_account
from imbue.chat.accounts import harness_for
from imbue.chat.accounts import index_path
from imbue.chat.accounts import read_index
from imbue.chat.accounts import resolve_account
from imbue.chat.accounts import set_mru
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import BACKGROUND_LIFECYCLE_STATE
from imbue.chat.activity_state import CompactionCause
from imbue.chat.activity_state import EXITED_LIFECYCLE_STATE
from imbue.chat.activity_state import RUNNING_LIFECYCLE_STATES
from imbue.chat.activity_state import UNKNOWN_LIFECYCLE_STATE
from imbue.chat.activity_state import WAITING_LIFECYCLE_STATE
from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.activity_state import is_turn_cut_off
from imbue.chat.activity_state import is_working_activity_state
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import MngrMessenger
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.agent_discovery import agent_state_dir
from imbue.chat.agent_discovery import delivered_or_raise
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.agent_discovery import get_host_dir
from imbue.chat.agent_discovery import read_claude_config_dir_from_env_file
from imbue.chat.authors import AuthorAnnotation
from imbue.chat.authors import author_of_send
from imbue.chat.authors import participant_keys_of
from imbue.chat.authors import resolve_author
from imbue.chat.authors import split_author_prefix
from imbue.chat.auto_open import AutoOpenLedger
from imbue.chat.auto_open import AutoOpenReactor
from imbue.chat.autocompact import ChatAutoCompactor
from imbue.chat.autocompact import compact_stale_opted_in_agents
from imbue.chat.background_tasks import BackgroundTask
from imbue.chat.background_tasks import BackgroundTaskReader
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_autocompact import read_autocompact_state
from imbue.chat.chat_autocompact import write_autocompact_state
from imbue.chat.chat_fast_mode import ChatFastModeState
from imbue.chat.chat_fast_mode import read_fast_mode_state
from imbue.chat.chat_fast_mode import write_fast_mode_state
from imbue.chat.chat_handoffs import ARCHIVED_AT_LABEL_KEY
from imbue.chat.chat_handoffs import CreationOutputTail
from imbue.chat.chat_handoffs import DEFAULT_PROMPT_TEMPLATE_PATH
from imbue.chat.chat_handoffs import HandoffCancelledError
from imbue.chat.chat_handoffs import HandoffDeps
from imbue.chat.chat_handoffs import HandoffRunner
from imbue.chat.chat_handoffs import HeldSendDelivery
from imbue.chat.chat_handoffs import SuccessorCreateSpec
from imbue.chat.chat_handoffs import archival_name_of
from imbue.chat.chat_handoffs import cancel_refused_detail
from imbue.chat.chat_handoffs import converging_detail
from imbue.chat.chat_handoffs import create_command_env
from imbue.chat.chat_handoffs import created_chat_agent_labels
from imbue.chat.chat_handoffs import deliver_held_send
from imbue.chat.chat_handoffs import failure_notice
from imbue.chat.chat_handoffs import has_user_turn
from imbue.chat.chat_handoffs import is_genuine_user_turn
from imbue.chat.chat_handoffs import mngr_failure_reason
from imbue.chat.chat_rebinds import RebindCancelledError
from imbue.chat.chat_rebinds import RebindDeps
from imbue.chat.chat_rebinds import RebindRunner
from imbue.chat.chat_rebinds import rebind_cancel_refused_detail
from imbue.chat.chat_rebinds import relabel_autocompact_command
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatHandoffRecord
from imbue.chat.chat_records import ChatRebindRecord
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import ChatRecordError
from imbue.chat.chat_records import ChatRecordStore
from imbue.chat.chat_records import DEFAULT_CHAT_RECORDS_ROOT
from imbue.chat.chat_records import InMemoryChatRecordStore
from imbue.chat.chat_records import is_seed_entry
from imbue.chat.chat_recurrences import ActiveAgentSight
from imbue.chat.chat_recurrences import InvalidRecurrenceRequestError
from imbue.chat.chat_recurrences import LeftInFlightFindings
from imbue.chat.chat_recurrences import LeftInFlightSettlement
from imbue.chat.chat_recurrences import NextAgentFinding
from imbue.chat.chat_recurrences import OPENING_ACCEPTANCE_SECONDS
from imbue.chat.chat_recurrences import RecurrenceAnswer
from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceDeps
from imbue.chat.chat_recurrences import RecurrenceFailed
from imbue.chat.chat_recurrences import RecurrenceInterruptedError
from imbue.chat.chat_recurrences import RecurrenceNotReadyError
from imbue.chat.chat_recurrences import RecurrenceRefusalReason
from imbue.chat.chat_recurrences import RecurrenceRefused
from imbue.chat.chat_recurrences import RecurrenceReplacement
from imbue.chat.chat_recurrences import RecurrenceRunner
from imbue.chat.chat_recurrences import RecurrenceStarted
from imbue.chat.chat_recurrences import RecurrenceUndo
from imbue.chat.chat_recurrences import ReplacementCheck
from imbue.chat.chat_recurrences import TakeUpCheck
from imbue.chat.chat_recurrences import UndoneReplacementClose
from imbue.chat.chat_recurrences import UnstartedRecurrenceEnding
from imbue.chat.chat_recurrences import chat_deleted_while_starting
from imbue.chat.chat_recurrences import current_recurrence_id
from imbue.chat.chat_recurrences import entry_of_chat_taken_up
from imbue.chat.chat_recurrences import entry_of_first_call_in_flight
from imbue.chat.chat_recurrences import entry_of_first_recurrence_started
from imbue.chat.chat_recurrences import entry_of_recurrence_started
from imbue.chat.chat_recurrences import entry_of_replacement_undone
from imbue.chat.chat_recurrences import entry_with_call_in_flight
from imbue.chat.chat_recurrences import entry_with_requests_abandoned
from imbue.chat.chat_recurrences import entry_without_abandoned_request
from imbue.chat.chat_recurrences import first_recurrence_answer
from imbue.chat.chat_recurrences import is_busy_status
from imbue.chat.chat_recurrences import next_agent_names
from imbue.chat.chat_recurrences import opening_taken_at
from imbue.chat.chat_recurrences import record_of_replacement_undone
from imbue.chat.chat_recurrences import recurrence_of_chat_taken_up
from imbue.chat.chat_recurrences import repeat_of_a_gone_chats_last_request
from imbue.chat.chat_recurrences import replacement_handoff_record
from imbue.chat.chat_recurrences import replacement_of_committed_call
from imbue.chat.chat_recurrences import replacement_refusal
from imbue.chat.chat_recurrences import replacement_started_answer
from imbue.chat.chat_recurrences import settlement_of_call_left_in_flight
from imbue.chat.chat_recurrences import sight_of_untracked_active_agent
from imbue.chat.chat_recurrences import swap_name
from imbue.chat.chat_recurrences import take_up_refusal
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.chat_seed import first_run_start_suggestions
from imbue.chat.chat_seed import is_first_run_seed
from imbue.chat.chat_seed import is_slash_command
from imbue.chat.chat_seed import mark_command_ahead_of_seed
from imbue.chat.chat_seed import mark_first_run_seed
from imbue.chat.chat_seed import read_seed_events
from imbue.chat.chat_seed import read_seed_first_message
from imbue.chat.chat_seed import seed_agent_info
from imbue.chat.chat_seed import seed_context_message
from imbue.chat.chat_seed import seed_events
from imbue.chat.chat_seed import write_seed_file
from imbue.chat.chat_seed import write_seed_first_message
from imbue.chat.chat_settings import ChatSettingsStore
from imbue.chat.chat_transcript import switch_event_id
from imbue.chat.compaction_status import COMPACTION_CAUSE_FIELD
from imbue.chat.compaction_status import COMPACTION_REQUEST_FILENAME
from imbue.chat.compaction_status import CompactionSignal
from imbue.chat.compaction_status import cause_of_compacting_marker
from imbue.chat.compaction_status import cause_of_last_compaction
from imbue.chat.compaction_status import is_context_compacted_event
from imbue.chat.compaction_status import read_compaction_request
from imbue.chat.compaction_status import read_compaction_signal
from imbue.chat.compaction_status import shown_compaction_cause
from imbue.chat.compaction_status import write_compaction_request
from imbue.chat.first_run import finish_provider_step
from imbue.chat.first_run import is_provider_step_pending
from imbue.chat.first_run import mark_provider_step_pending
from imbue.chat.first_run_tree import FirstConversationState
from imbue.chat.first_run_tree import FirstRunTree
from imbue.chat.first_run_tree import FirstRunTreeStep
from imbue.chat.first_run_tree import next_first_run_tree
from imbue.chat.first_run_tree import picked_first_run_suggestion
from imbue.chat.first_run_tree import read_first_run_tree
from imbue.chat.first_run_tree import write_first_run_tree
from imbue.chat.harnesses.account_binding import AccountLaneUnavailableError
from imbue.chat.harnesses.account_binding import BindingError
from imbue.chat.harnesses.activity import HarnessActivityTracker
from imbue.chat.harnesses.agent_file_poll import AgentFilePoller
from imbue.chat.harnesses.agent_file_poll import call_guarded
from imbue.chat.harnesses.binding import is_rebind_supported
from imbue.chat.harnesses.binding import resolve_binding
from imbue.chat.harnesses.codex.live_user_turns import drop_live_user_turns
from imbue.chat.harnesses.codex.live_user_turns import note_live_user_turn
from imbue.chat.harnesses.error_patterns import USAGE_LIMIT_KIND
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.harness_type import DEFAULT_HARNESS
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.harness_type import chat_kind_of
from imbue.chat.harnesses.harness_type import parse_harness
from imbue.chat.harnesses.lanes import HARNESS_LABEL
from imbue.chat.harnesses.message_display import MessageDisplay
from imbue.chat.harnesses.message_display import answered_request_id
from imbue.chat.harnesses.message_display import classify_delivered_message
from imbue.chat.harnesses.message_display import classify_user_message
from imbue.chat.harnesses.message_display import is_spoken_turn
from imbue.chat.harnesses.model import InvalidModelPickError
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelChoice
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.model import resolve_model_choice
from imbue.chat.harnesses.model import validate_model_pick
from imbue.chat.harnesses.registry import build_account_binding
from imbue.chat.harnesses.registry import build_interrupt_to_composer
from imbue.chat.harnesses.registry import build_resolver
from imbue.chat.harnesses.registry import build_shoulder_tap
from imbue.chat.harnesses.registry import build_tracker
from imbue.chat.harnesses.registry import get_catalog
from imbue.chat.harnesses.registry import get_harness_spec
from imbue.chat.harnesses.registry import get_model_state_path
from imbue.chat.harnesses.registry import get_usage_state_path
from imbue.chat.harnesses.session import AgentHarnessSession
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps
from imbue.chat.harnesses.session_watcher import StreamedReply
from imbue.chat.harnesses.session_watcher import TRANSCRIPT_CLOCK_SLACK_SECONDS
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.harnesses.startup_readiness import is_harness_starting_up
from imbue.chat.imbue_studio_notifications import ImbueStudioNotificationsClient
from imbue.chat.limit_retry import ArmedLimitRetry
from imbue.chat.limit_retry import LimitRetryRefusedError
from imbue.chat.limit_retry import LimitRetryScheduler
from imbue.chat.main_chat import MAIN_CHAT_INTRODUCTION
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.main_chat import MainChatCandidate
from imbue.chat.main_chat import MainChatStore
from imbue.chat.main_chat import resolved_main_chat_id
from imbue.chat.message_stamps import MessageStampStore
from imbue.chat.model_prices import ModelPriceTable
from imbue.chat.models import ActiveAgentSnapshot
from imbue.chat.models import AgentCreationError
from imbue.chat.models import AgentDestroyError
from imbue.chat.models import AgentEventsStatus
from imbue.chat.models import AgentNameConflictError
from imbue.chat.models import AgentRenameError
from imbue.chat.models import AgentStateItem
from imbue.chat.models import AgentStopError
from imbue.chat.models import BackgroundTaskSnapshot
from imbue.chat.models import ChatAccountBinding
from imbue.chat.models import ChatConvergingError
from imbue.chat.models import ChatCreationOutcome
from imbue.chat.models import ChatPartlyDestroyedError
from imbue.chat.models import ChatSegmentInfo
from imbue.chat.models import ChatSnapshot
from imbue.chat.models import ConnectReplay
from imbue.chat.models import CreatedChat
from imbue.chat.models import CurrentRecurrence
from imbue.chat.models import DiscardedChat
from imbue.chat.models import DisplayDecisionFields
from imbue.chat.models import HandoffError
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HandoffState
from imbue.chat.models import HeldSend
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import HeldSendSnapshot
from imbue.chat.models import MessageAuthorFields
from imbue.chat.models import ModelApplyError
from imbue.chat.models import ModelPick
from imbue.chat.models import ModelPickRejectedError
from imbue.chat.models import NoProviderAccountError
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatAsShown
from imbue.chat.models import ProvisionalChatPhase
from imbue.chat.models import QueuedMessageState
from imbue.chat.models import RecurrenceMembership
from imbue.chat.models import ResentSendSnapshot
from imbue.chat.models import SignedOutAccountError
from imbue.chat.models import TransitionKind
from imbue.chat.naming import AUTO_NAME_WORD
from imbue.chat.naming import canonical_agent_name
from imbue.chat.naming import first_free_numbered_name
from imbue.chat.naming import first_free_title
from imbue.chat.naming import is_minted_chat_name
from imbue.chat.naming import is_name_conflict
from imbue.chat.onboarding_markers import set_onboarding_marker
from imbue.chat.oom_prioritizer import ChatOomPrioritizer
from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceTracker
from imbue.chat.primitives import AgentKind
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatKind
from imbue.chat.primitives import ChatStatus
from imbue.chat.primitives import CreateTemplate
from imbue.chat.primitives import RECURRENCE_ID_ENV_VAR
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.primitives import parse_chat_ref
from imbue.chat.primitives import recurrence_id_of_first_agent
from imbue.chat.recurrence_cleanup import KEPT_RECURRENCES
from imbue.chat.recurrence_cleanup import prunable_agent_ids
from imbue.chat.recurrence_cleanup import recurrences_of_agents
from imbue.chat.recurrence_cleanup import workers_to_stop
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import FinishedRecurrenceRequest
from imbue.chat.recurring_chats import InMemoryRecurringChatsStore
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import RecurringChatsError
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsStore
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.chat.recurring_chats import UnreadableRecurringChatsError
from imbue.chat.sign_in_notices import SIGN_IN_NEEDED_MESSAGE
from imbue.chat.sign_in_notices import SIGN_IN_NEEDED_TITLE
from imbue.chat.sign_in_notices import SignInFailureNotices
from imbue.chat.suggestion_store import ChatSuggestionStore
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.usage_breakdown import SegmentLedger
from imbue.chat.usage_breakdown import SegmentMeta
from imbue.chat.usage_breakdown import SegmentUsage
from imbue.chat.usage_breakdown import account_label_of
from imbue.chat.usage_breakdown import combine_segments
from imbue.chat.usage_breakdown import ledger_of
from imbue.chat.usage_breakdown import reply_figures_of
from imbue.chat.usage_breakdown import segment_usage
from imbue.chat.usage_breakdown import spans_of
from imbue.chat.usage_breakdown import totals_of
from imbue.chat.usage_state import AccountLimits
from imbue.chat.usage_state import AgentUsage
from imbue.chat.usage_state import BillingKind
from imbue.chat.usage_state import COST_BASELINE_NAME
from imbue.chat.usage_state import CostBaseline
from imbue.chat.usage_state import SessionCostCounter
from imbue.chat.usage_state import UsageStateFile
from imbue.chat.usage_state import cost_since
from imbue.chat.usage_state import count_session_cost
from imbue.chat.usage_state import derive_usage
from imbue.chat.usage_state import read_cost_history
from imbue.chat.usage_state import read_session_cost_counter
from imbue.chat.usage_state import read_usage_state
from imbue.chat.usage_state import with_account_move
from imbue.chat.usage_state import write_cost_history
from imbue.chat.worker_labels import AGENT_CREATED_LABEL_KEY
from imbue.chat.worker_labels import CHAT_ID_LABEL_KEY
from imbue.chat.worker_labels import LEAD_AGENT_LABEL
from imbue.chat.worker_labels import WORKER_LAUNCH_LABEL_KEYS
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.concurrency_group.concurrency_group import ConcurrencyGroup
from imbue.concurrency_group.errors import ConcurrencyGroupError
from imbue.concurrency_group.event_utils import ShutdownEvent
from imbue.concurrency_group.subprocess_utils import FinishedProcess
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.mngr.agents.tui_utils import RELAXED_CONFIRMATION_TIMEOUT_SECONDS
from imbue.mngr.api.find import AgentMatch
from imbue.mngr.api.observe import AgentRemovedEvent
from imbue.mngr.api.observe import AgentStateEvent
from imbue.mngr.api.observe import FULL_STATE_INTERVAL_SECONDS
from imbue.mngr.api.observe import FullAgentStateEvent
from imbue.mngr.api.observe import ObserveEventFollower
from imbue.mngr.api.observe import parse_observe_event_line
from imbue.mngr.errors import AgentNotFoundError
from imbue.mngr.errors import MngrError
from imbue.mngr.interfaces.data_types import AgentDetails
from imbue.mngr.primitives import AgentId
from imbue.mngr.primitives import HostName

# The role template every UI-created agent gets. The harness is chosen separately via
# `--type` (see `_build_chat_create_command`); only the role varies in the template list,
# and it travels as `harness`, not folded into the role name.
CHAT_ROLE_TEMPLATE: Final[CreateTemplate] = CreateTemplate.CHAT

# The ``-S`` that waves the claude version check for one create: the in-container mngr
# refuses every claude create on a pin mismatch, including the update run that would fix
# it, so ``message_chat.py --create`` asks for it on every chat it makes from outside.
SKIP_CLAUDE_INSTALLATION_CHECK_SETTING: Final[str] = "agent_types.claude.check_installation=false"
# How long a room waits on a chat its mention asked before the wait is dropped: an agent that never posts back (one
# that answered elsewhere, or not at all) must not leave the room's row working for good.
AWAITING_CHAT_TIMEOUT_SECONDS: Final[float] = 300.0
# The ``-S`` settings a room's create carries, clearing the create defaults' account label and environment for that
# invocation (an empty value clears a list-valued config default); mngr refuses the clear as a narrowing of the
# local settings unless the create's environment opts in (``create_command_env``).
ROOM_CREATE_SETTINGS: Final[tuple[str, ...]] = ("-S", "commands.create.label=", "-S", "commands.create.env=")

# The labels a chat create sets from what it knows (``_build_chat_create_command`` and the
# handoff's successor labels); a caller's extra labels may not restate them.
APP_OWNED_LABEL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "user_created",
        "display_name",
        ACCOUNT_LABEL_KEY,
        "project",
        CHAT_ID_LABEL_KEY,
        "chat_seq",
        "autocompact",
        RECURRENCE_ID_LABEL_KEY,
        RECURRENCE_SEQ_LABEL_KEY,
    }
)

# How long a create the caller waits on may run before the wait answers on its own. A
# create that takes this long has hung past every readiness budget in the template.
CHAT_CREATION_WAIT_TIMEOUT_SECONDS: Final[float] = 300.0

NO_USABLE_NAME_CHARACTERS_SENTENCE: Final[str] = "Pick a name with at least one letter or number."
# What a switch refused for a chat that cannot move to the picked account says; the dialog offers a new chat there.
CANNOT_MOVE_TO_ACCOUNT_SENTENCE: Final[str] = (
    "This chat can't be moved to that account. Start a new chat on it instead."
)
CANNOT_MOVE_TO_ACCOUNT_KIND: Final[str] = "cannot_move_to_account"
# A cancel of a switch that already finished or was called off: nothing failed.
NOTHING_TO_CANCEL_SENTENCE: Final[str] = "This chat has already finished moving. There's nothing to cancel."
NOTHING_TO_CANCEL_KIND: Final[str] = "nothing_to_cancel"

_DEFAULT_MNGR_BINARY = "mngr"
# The production messenger: a stateless, frozen value whose discover/send are the
# real mngr calls, so one shared instance is the default for every built manager.
_DEFAULT_MESSENGER: Final[MngrMessenger] = MngrMessenger()


# How often the session sweep retries the live backend of every tracked agent that does not
# have one yet (see ``_reconnect_pending_sessions``). Also bounds the service's idle wake-up
# rate, which costs ~3x under gVisor.
_SESSION_SWEEP_INTERVAL_SECONDS: Final[float] = 10.0
# How long a page that connects is told of a chat deleted while it was created, with the messages dropped with it:
# far longer than a page's socket stays down while the page is still open.
_DISCARD_REPLAYED_SECONDS: Final[float] = 15 * 60.0

# How long after starting the main chat's stopped agent another start is not tried, so one that fails (or that
# the observe stream has not caught up with yet) is not retried on every chat-list push.
MAIN_CHAT_WAKE_RETRY_SECONDS: Final[float] = 60.0
# How long one ``mngr start`` of the main chat's agent may take.
_MAIN_CHAT_WAKE_TIMEOUT_SECONDS: Final[float] = 60.0

# How long one ``mngr rename`` / ``mngr label`` may take. Both edit the
# provider's persisted agent data (rename also moves the tmux session on a live
# host), so they are short local operations -- but they run inside a request the
# user is waiting on, so they are bounded rather than left to hang.
_RENAME_TIMEOUT_SECONDS: Final[float] = 30.0
# What the note of a switch calls the account the chat moved off when the account store no longer lists it.
_UNLISTED_ACCOUNT_LABEL: Final[str] = "an account no longer signed in"
# What it calls the account of an agent that ran on none (a room).
_NO_ACCOUNT_LABEL: Final[str] = "no account"

# How far back a resend looks for the turn a failure refused: the user's message and the failure
# answering it sit at the very end of the transcript, a few events at most.
_REFUSAL_TAIL_EVENTS: Final[int] = 50

# How long a delivered resend may take to show in the transcript before its chat stops reporting it as on its way.
_RESENT_TURN_LANDING_TIMEOUT_SECONDS: Final[float] = 10.0
_RESENT_TURN_LANDING_POLL_SECONDS: Final[float] = 0.25

# How long a delivered message the transcript has not shown is kept for sending again should the agent's process
# exit: far longer than any harness takes to write one down, short of sending a stale message hours on.
_UNRECORDED_SEND_KEPT_SECONDS: Final[float] = 30 * 60.0
# How many messages sent a second time a chat keeps for its "Sent again" lines.
_RESENT_SENDS_KEPT_PER_CHAT: Final[int] = 20

# A finished harness task's notice normally starts a turn at once; the marker of one whose notice
# starts none (a task the user stopped from the harness's own task list) goes after this many
# background-task poller passes instead.
_FINISHED_TASK_TURN_GRACE_PASSES: Final[int] = 3

# How long a recurrence waits for a send already on its way to the chat's previous agent before it stops that agent:
# longer than a send's own wait for a stopped agent to start, with mngr's delivery on top.
_RECURRENCE_SEND_LANDING_WAIT_SECONDS: Final[float] = 60.0
_RECURRENCE_SEND_LANDING_POLL_SECONDS: Final[float] = 0.1

# What a switch refused while a recurrence is starting on the chat tells the user (the 409's ``detail``, shown as is).
_RECURRENCE_STARTING_DETAIL: Final[str] = (
    "This chat is starting a new recurrence; wait for it to start, then try again."
)

# What a recurrence call refused while a restart a request asked for runs on the chat's agent is told.
_RESTARTING_ON_REQUEST_DETAIL: Final[str] = "The chat's agent is being restarted. Ask again once it is up."

# What a waited create says of a chat that was deleted while its create ran.
_CHAT_DELETED_WHILE_CREATED_DETAIL: Final[str] = "The chat was deleted while it was being created."

# Cap on the ``uv sync --all-packages --frozen`` a failed chat create runs before it retries; a sync
# with nothing to do takes well under a second.
_VENV_SYNC_TIMEOUT_SECONDS: Final[float] = 300.0

# Cap on the `mngr destroy` subprocess. A destroy measured ~16s idle on this
# class of host (mngr CLI startup + discovery + teardown + inline worktree gc)
# and degrades under load, so a tight cap would SIGTERM real destroys mid-
# teardown (a partial destroy the user sees as a 500). Every internal mngr
# cleanup step is itself bounded, so destroy cannot hang indefinitely: a
# generous cap only converts spurious kills into patience. ``mngr stop`` rides
# the same CLI startup and host-lock path, so it shares the bound.
DESTROY_TIMEOUT_SECONDS: Final[float] = 120.0
# How many of the observe stream's full snapshots may omit an agent this server created before it
# is let go. A create lands seconds before the stream reports it, so one snapshot can legitimately
# predate the agent; two say it is not there at all (it died before the stream ever saw it).
FULL_SNAPSHOTS_BEFORE_A_CREATED_AGENT_IS_LET_GO: Final[int] = 2


# How long a pending request or a ``compacting`` marker may show as in progress: one still
# running after this never got its completion (a cancelled compaction, a failed summarization, a crash).
PENDING_COMPACTION_TIMEOUT_SECONDS: Final[float] = 600.0

# The same timeout for a request on an agent no session watcher reads, since no compacted event can end it.
UNWATCHED_PENDING_COMPACTION_TIMEOUT_SECONDS: Final[float] = 180.0

# How recent a ``last_compaction.json`` must be to name the cause of a compacted event the chat
# holds no record for: the event lands seconds after the hook writes the file, so an older file
# belongs to an earlier compaction.
LAST_COMPACTION_RECORD_MAX_AGE_SECONDS: Final[float] = 300.0


# The create template a chat's launch stacks on ``chat`` (``.mngr/settings.toml``) when the chat's
# fast mode (``chat_fast_mode.py``) calls for it: it launches claude in fast mode. A harness whose spec
# sets ``is_launch_fast_switched`` (codex) is switched fast once it is up instead (``apply_launch_fast_mode``).
FAST_ROLE_TEMPLATE: Final[str] = "fast"


@pure
def launch_role_templates(is_fast: bool) -> tuple[str, ...]:
    """The templates a chat create stacks beyond the caller's: fast mode when the chat's mode calls for it."""
    return (FAST_ROLE_TEMPLATE,) if is_fast else ()


@pure
def launch_fast_identity(fast_mode: ChatFastModeState, live: ModelIdentity | None) -> ModelIdentity | None:
    """The selection a just-launched agent is switched to so it runs fast, or None when its chat does not launch fast.

    Only the fast axis is switched, so the model and effort are the agent's own, as far as it has recorded them.
    """
    if not fast_mode.launches_fast:
        return None
    if live is None:
        return ModelIdentity(model_id="", effort=None, fast=True)
    return live.model_copy_update(to_update(live.field_ref().fast, True))


@pure
def is_first_message_after_create(harness: HarnessType, is_picked: bool, launches_fast: bool) -> bool:
    """Whether a new chat's first message follows its create rather than riding it as ``--message``.

    ``mngr create --message`` starts the first turn itself, so whatever has to be set before that
    turn makes the message follow the create: a model pick, or fast mode on a harness that takes it
    as a switch once the agent is up. A room's message follows it too: typed into the reader's pane
    it would be the workspace agent's words, not the sender's.
    """
    if is_picked or harness is HarnessType.ROOM:
        return True
    return launches_fast and get_harness_spec(harness).is_launch_fast_switched


@pure
def explicit_chat_name(requested_name: str) -> str:
    """The name a caller asked a new chat to carry, stripped; empty for none.

    Raises ``AgentCreationError`` for a name with no usable characters, one ``mngr create``
    could not take as the agent's name.
    """
    explicit_name = requested_name.strip()
    if explicit_name and not canonical_agent_name(explicit_name):
        raise AgentCreationError(
            f"Chat name '{explicit_name}' contains no usable characters",
            NO_USABLE_NAME_CHARACTERS_SENTENCE,
            is_routine=True,
        )
    return explicit_name


@pure
def seeded_provisional_chats(record_by_chat_id: Mapping[ChatId, ChatRecord]) -> dict[ChatId, ProvisionalChat]:
    """The provisional chats a build restores: every seeded chat still waiting for its first message.

    A seeded chat's record exists before any agent does (its seed is its first member), so the
    records are what survive a restart of this app; the provisional record, which is in memory,
    is rebuilt from them.
    """
    return {
        chat_id: ProvisionalChat(
            chat_id=chat_id,
            name=record.chosen_name or record.seed_title or "",
            phase=ProvisionalChatPhase.AWAITING_FIRST_SEND,
            is_seeded=True,
        )
        for chat_id, record in record_by_chat_id.items()
        if record.is_seed_only
    }


def _chat_project_label(primary_labels: dict[str, str], project_id: str) -> str:
    """The ``project`` label value a new chat agent should carry.

    Chats are agents, and mngr already propagates an agent's ``project`` label
    to the children it spawns, so a chat created inside a project records that
    project here and its children inherit it. The label names the chat's
    *originating* project rather than an owner: membership is many-to-many, and
    what a view shows is its own member list, so this is where a chat starts out
    filed and not where it is stuck. A chat created outside any project inherits
    whatever the primary agent carries, and one left with no label at all is
    filed nowhere -- which costs it nothing, since Everything lists every object
    on the machine.
    """
    if project_id:
        return project_id
    return primary_labels.get("project", "")


def _build_chat_create_command(
    mngr_binary: str,
    name: str,
    chat_id: ChatId,
    agent_id: str,
    primary_labels: dict[str, str],
    harness: HarnessType,
    extra_role_templates: tuple[str, ...] = (),
    project_id: str = "",
    account_args: Sequence[str] = (),
    initial_message: str = "",
    extra_labels: Sequence[str] = (),
    create_template: CreateTemplate = CHAT_ROLE_TEMPLATE,
    recurrence: RecurrenceMembership | None = None,
    work_dir: Path | None = None,
) -> list[str]:
    """Build the ``mngr create`` argv for a chat's agent on a given harness.

    The harness is selected with ``--type <harness>`` (which resolves
    ``[agent_types.<harness>]`` directly), and the role template ``create_template``
    supplies everything else -- the shared work directory and, for `chat`, the output
    style; a routine's agent is built from `automation` instead. A room takes no role
    template, so it ignores ``create_template`` as it does ``extra_role_templates``. Every harness
    shares this one builder: adding a harness means passing a different name here, not
    writing another near-identical builder, and not adding a per-harness create template.
    ``MINDS_CHAT_ID`` names the chat the agent belongs to in its env file, so the agent and
    every skill it runs can address the chat rather than themselves. An agent of a recurrence carries
    ``recurrence_id`` beside it, as a label and a variable, and the recurrence's number as the label
    ``recurrence_seq``. A worker's successor (``create_template`` ``worker``) runs in place in ``work_dir``, the
    retiring worker's worktree, and is not ``user_created``.

    Pure: argv assembly only, so the repo<->mngr CLI contract is testable against the
    live CLI without constructing an ``AgentManager`` or running a subprocess (see
    ``agent_manager_test.py``).
    """
    cmd = [
        mngr_binary,
        "create",
        canonical_agent_name(name) or name,
        "--id",
        agent_id,
        "--transfer",
        "none",
        "--type",
        harness,
        # A room's agent is its reader (the multiplayer spec, section 7.3): the chat template's output style and
        # role, and every role template stacked on it, are an AI agent's, and a room should be up whenever the
        # host is, since every message appends to its transcript. The workspace's create defaults stamp the
        # default account's label and environment onto every create; a room runs on no account, so its create
        # clears both for this one invocation (the room's own labels below are restored on top by mngr).
        *(
            ("--start-on-boot", *ROOM_CREATE_SETTINGS)
            if harness is HarnessType.ROOM
            else (
                "--template",
                create_template,
                *[arg for role in extra_role_templates for arg in ("--template", role)],
            )
        ),
        # Tags this as a user-created agent so the OOM launch wrapper puts it in the
        # dynamic chat band (re-tagged from live UI engagement), not the worker band.
        *(() if create_template is CreateTemplate.WORKER else ("--label", "user_created=true")),
        *(() if work_dir is None else ("--source", f":{work_dir}")),
        # The name the user sees. Its canonical form is the agent name above --
        # the pairing newer mngr enforces -- and it is what ``mngr list`` and
        # the workspace's own surfaces show.
        "--label",
        f"display_name={name}",
        "--env",
        f"MINDS_CHAT_ID={chat_id}",
        *(
            ()
            if recurrence is None
            else (
                "--label",
                f"{RECURRENCE_ID_LABEL_KEY}={recurrence.recurrence_id}",
                "--label",
                f"{RECURRENCE_SEQ_LABEL_KEY}={recurrence.recurrence_seq}",
                "--env",
                f"{RECURRENCE_ID_ENV_VAR}={recurrence.recurrence_id}",
            )
        ),
        "--no-connect",
    ]
    # The project the chat starts out filed in: the one it was created inside
    # when there is one, else whatever the primary agent carries. The chat agent
    # belongs to its workspace by sharing the host; it carries no workspace
    # label. (Fast mode rides the ``fast`` create template or a switch after the
    # create, so the builder takes no fast-mode flag.)
    project_label = _chat_project_label(primary_labels, project_id)
    if project_label:
        cmd.extend(["--label", f"project={project_label}"])
    # The account this chat runs on, if any. These come from the harness binding's ``create_args`` and have
    # to ride the create rather than follow it: ``mngr create`` provisions, starts, waits for
    # readiness and delivers the first message before returning, so a repoint afterwards
    # lands after the first turn has already run on the wrong credential.
    cmd.extend(account_args)
    # What this create carries beyond what the builder knows; ``create_chat`` screens an outside
    # caller's own labels against ``APP_OWNED_LABEL_KEYS`` first.
    for label in extra_labels:
        cmd.extend(["--label", label])
    # The seeded first message rides the create too, for the same reason: mngr delivers it
    # once the harness signals readiness. A create that has a model to apply first withholds
    # its message and sends it afterwards, so it passes none here.
    if initial_message:
        cmd.extend(["--message", initial_message])
    return cmd


def _account_binding_args(harness: HarnessType, account_id: str, state_dir: Path) -> list[str]:
    """The ``mngr create`` arguments that bind a new agent to an account, for every chat create; none for a room,
    which runs on no account.

    The binding is invisible from the outside once mngr has baked the command, so it is also
    recorded as a label: it is how the UI shows which account a chat runs on, and how a
    re-auth knows which chats it just revived.
    """
    if not account_id:
        return []
    return [
        *build_account_binding(harness).create_args(account_dir(account_id), state_dir),
        "--label",
        f"account={account_id}",
    ]


def _build_chat_rename_command(mngr_binary: str, agent_id: str, name: str) -> list[str]:
    """Build the ``mngr rename`` argv that renames a chat agent to a typed name.

    The mirror image of ``_build_chat_create_command``'s naming: the agent is
    addressed by id (an agent address accepts either an id or a name, and the id
    cannot go stale under a rename), and it is given the *canonical* form of the
    typed name plus the typed name itself as a ``display_name`` label. Sending
    the pair explicitly is what makes this work against an mngr that
    predates free-form names, exactly as the create path does; the label rides
    the same atomic write as the rename, so no observer sees the renamed agent
    without it.

    Pure: argv assembly only, so the repo<->mngr CLI contract is testable
    against the live CLI without a subprocess (see ``agent_manager_test.py``).
    """
    return [
        mngr_binary,
        "rename",
        agent_id,
        canonical_agent_name(name) or name,
        "--label",
        f"display_name={name}",
    ]


def _rename_failure_detail(cmd: list[str], result: FinishedProcess) -> str:
    """Why a rename subprocess failed, in terms the user can act on.

    ``run_local_command_modern_version`` reports a killed process as a NEGATIVE
    return code carrying the signal number, so the plain "exited with code"
    wording turned our own timeout into "exited with code -15" -- a number that
    says nothing about what happened or what to do next. The timeout is named
    off ``result.is_timed_out`` -- the flag the runner sets exactly when the
    ``timeout`` it was given ran out -- rather than inferred from the SIGTERM
    it sends, so a timeout that had to escalate to SIGKILL still reads as the
    timeout it was, and a signal from anything else (the OOM shedder, say)
    does not. It is the common case by far (see ``_RENAME_TIMEOUT_SECONDS``):
    the rename shells out to the mngr CLI, whose startup alone is seconds, so
    a loaded host reaches the cap without anything being wrong with the name.
    It also outranks whatever partial stderr escaped before the kill, since
    the timeout is the actual cause.

    Its wording deliberately does not promise the rename did not happen. The
    subprocess is stopped partway, and a rename both rewrites the provider's
    persisted agent data and moves the tmux session on a live host, so which of
    those landed is genuinely unknown from here.
    """
    if result.is_timed_out:
        return (
            f"'{cmd[1]}' did not finish within {_RENAME_TIMEOUT_SECONDS:.0f}s and was stopped, "
            "so the new name may or may not have been applied -- reopen the workspace to see which"
        )
    stderr = result.stderr.strip()
    if stderr:
        return stderr
    if result.returncode is not None and result.returncode < 0:
        return f"'{cmd[1]}' was stopped by signal {-result.returncode}"
    return f"'{cmd[1]}' exited with code {result.returncode}"


def _build_chat_stop_command(mngr_binary: str, agent_name: str) -> list[str]:
    """Build the ``mngr stop`` argv for one agent. Pure, so the CLI contract is testable without a subprocess."""
    return [mngr_binary, "stop", agent_name]


def _build_chat_destroy_command(mngr_binary: str, agent_ids: Sequence[str]) -> list[str]:
    """Build the one ``mngr destroy --force`` argv that names a chat's agents, archived ones included.

    The agents are addressed by id, which a rename never changes, so an archived member's
    archival name need not be known here. Pure: argv assembly only, so the repo<->mngr CLI
    contract is testable against the live CLI without a subprocess.
    """
    return [mngr_binary, "destroy", *agent_ids, "--force"]


def _build_chat_display_label_command(mngr_binary: str, agent_id: str, name: str) -> list[str]:
    """Build the ``mngr label`` argv for a display-only rename.

    Used when the new name's canonical form IS the agent's current true name
    (e.g. "chat 2" -> "Chat 2"): only the human-readable half moves, so the
    label is rewritten without renaming anything. Pure (see above).
    """
    return [
        mngr_binary,
        "label",
        agent_id,
        "--label",
        f"display_name={name}",
    ]


_DecidedT = TypeVar("_DecidedT", bound=DisplayDecisionFields)


@pure
def _with_display_decision(message: _DecidedT, decision: MessageDisplay | None) -> _DecidedT:
    """``message`` carrying the render decision its text would get in the transcript."""
    if decision is None:
        return message
    return message.model_copy_update(
        to_update(message.field_ref().display, decision.display),
        to_update(message.field_ref().display_label, decision.display_label),
        to_update(message.field_ref().display_body, decision.display_body),
        to_update(message.field_ref().resolution, decision.resolution),
        to_update(message.field_ref().display_details, decision.display_details),
    )


_AuthoredT = TypeVar("_AuthoredT", bound=MessageAuthorFields)


@pure
def _with_author(message: _AuthoredT, author: tuple[ParticipantKey, str] | None) -> _AuthoredT:
    """``message`` carrying the author its turn will be stamped with; unchanged for an unattributed one (None),
    which is the owner's."""
    if author is None:
        return message
    return message.model_copy_update(
        to_update(message.field_ref().author, author[0]),
        to_update(message.field_ref().author_name, author[1]),
    )


def _queued_message_state(entry: Mapping[str, Any]) -> QueuedMessageState:
    """One harness's queued entry on the wire, carrying the render decision its content would get in the transcript:
    the content is the text as delivered, so a non-owner's carries their author prefix, which the decision reads
    past."""
    queued = QueuedMessageState.model_validate(entry)
    return _with_display_decision(queued, classify_delivered_message(queued.content))


@pure
def _authored_queue(
    queued_messages: Sequence[QueuedMessageState], annotations: Sequence[AuthorAnnotation]
) -> tuple[QueuedMessageState, ...]:
    """The queue with each entry's author, joined from the chat's annotations as its transcript turn's will be."""
    return tuple(
        _with_author(queued, resolve_author(queued.content, queued.timestamp, annotations))
        for queued in queued_messages
    )


@pure
def _authored_held_sends(
    held_sends: Sequence[HeldSendSnapshot], annotations: Sequence[AuthorAnnotation]
) -> tuple[HeldSendSnapshot, ...]:
    """The held sends with each one's author, joined from the annotation recorded under its message id."""
    return tuple(_with_author(held, author_of_send(held.message_id, annotations)) for held in held_sends)


# AgentMatch requires a host_name, but the send path never reads it -- it groups
# and resolves hosts by host_id + provider_name (see mngr's group_agents_by_host /
# send_message_to_agents). So we don't track real host names: the cached match
# carries this placeholder, which only ever flows back into send_message_to_agents.
_UNUSED_HOST_NAME: Final[HostName] = HostName("unknown")


def _build_agent_match(agent: AgentDetails) -> AgentMatch:
    """Assemble the messaging-location AgentMatch for an observed agent.

    Addressed by agent_id + host_id + provider_name (sourced from the agent's
    nested host details); host_name is a placeholder (see `_UNUSED_HOST_NAME`).
    """
    return AgentMatch(
        agent_id=agent.id,
        agent_name=agent.name,
        host_id=agent.host.id,
        host_name=_UNUSED_HOST_NAME,
        provider_name=agent.host.provider_name,
    )


@pure
def is_turn_in_flight(activity_state: ActivityState | None) -> bool:
    return activity_state in (ActivityState.THINKING, ActivityState.TOOL_RUNNING)


@pure
def resolve_is_busy(
    *,
    activity_state: ActivityState | None,
    is_turn_closing: bool,
    lifecycle_state: str,
    has_background_task: bool,
) -> bool:
    """Whether the agent will resume on its own rather than waiting on the user.

    Each signal reaches what the others cannot. The transcript tail and the closing turn cover a
    turn the observe stream has not caught up with. The RUNNING_BACKGROUND lifecycle covers every
    task kind the harness names. A task marker covers a detached ``run_in_background`` runner,
    which never reaches the harness's payload and so can never show up as the lifecycle, and the
    task kinds this workspace records that the lifecycle has not reported yet.

    CLEANUP: this workspace records the harness's own background tasks itself, in
    `claude_background_task_hooks.py`, from the same turn-end payload mngr reads for
    RUNNING_BACKGROUND -- so those two track the same work. Two things have to change before that
    duplicate can go, and the first is not ours:

    1. Every chat has to report the lifecycle. mngr writes both halves an agent needs -- the
       work-lease library and the harness's turn-end hook -- into the agent's own state dir at
       create, and the hook the harness runs is that copy, so bumping the mngr pin leaves existing
       chats running their older one. A turn end does not opt them in. They report WAITING until
       recreated, and our markers are the only signal they have.
    2. A lease has to carry what the task row shows: what each task is, and when it started,
       preserved across the turn ends that rewrite the lease set. A lease carries a name and a
       deadline, so today the row would lose its description and its elapsed time.
    """
    return (
        is_turn_in_flight(activity_state)
        or is_turn_closing
        or lifecycle_state == BACKGROUND_LIFECYCLE_STATE
        or has_background_task
    )


# How old an agent the observer has never read alive must be before a dead reading of it counts. The observer
# probes a new agent once, when it finds it, and that probe can land before the harness is up: the agent reads
# STOPPED, DONE or REPLACED while it starts. A harness whose hooks write no activity event (codex) is not read
# again until something else re-probes the host, at the latest the observer's full snapshot every
# ``FULL_STATE_INTERVAL_SECONDS``. ``mngr create`` tears down an agent that is not ready within its ready timeout,
# so by this age, the snapshot interval plus a margin for the create itself, the observer has read the agent
# after it came up. Holding a dead reading for this long costs little: an agent that really died on launch reads
# idle instead of stopped, and a send to it still starts it.
UNSEEN_AGENT_DEAD_READING_HOLD: Final[timedelta] = timedelta(seconds=FULL_STATE_INTERVAL_SECONDS + 120.0)


@pure
def listed_lifecycle_state(observed_state: str, create_time: datetime, is_seen_alive: bool, now: datetime) -> str:
    """The lifecycle the agent table lists for an observed agent.

    A dead reading of an agent younger than ``UNSEEN_AGENT_DEAD_READING_HOLD`` that the observer has never read
    alive is listed UNKNOWN, the reading that is no evidence either way, so nothing acts on a chat that is still
    starting as if it had stopped. Every other reading is listed as observed: an agent read alive once that then
    reads dead is stopped at once.
    """
    if is_seen_alive or not is_lifecycle_dead(observed_state):
        return observed_state
    if now - create_time >= UNSEEN_AGENT_DEAD_READING_HOLD:
        return observed_state
    return UNKNOWN_LIFECYCLE_STATE


@pure
def chat_status_for_agent(
    lifecycle_state: str,
    activity_state: ActivityState | None,
    is_permission_pending: bool,
    is_busy: bool,
    is_turn_closing: bool,
    is_interrupted: bool,
) -> ChatStatus:
    """The chat row's status rule: an interrupted turn wins, then a dead lifecycle, then a pending permission, then a
    live turn, a compaction or a turn still closing, then a busy chat (one a pending background task will wake).

    What counts as busy is :func:`resolve_is_busy`'s question.
    """
    if is_interrupted:
        return ChatStatus.INTERRUPTED
    if is_lifecycle_dead(lifecycle_state):
        return ChatStatus.STOPPED
    if is_permission_pending:
        return ChatStatus.ATTENTION
    if (activity_state is not None and is_working_activity_state(activity_state)) or is_turn_closing:
        return ChatStatus.WORKING
    if is_busy:
        return ChatStatus.BACKGROUND
    return ChatStatus.IDLE


UNREADABLE_CHAT_BUSY_REASON: Final[str] = "in a state the chat app cannot read"


@pure
def restart_busy_reason(
    lifecycle_state: str,
    activity_state: ActivityState | None,
    is_active_marker_present: bool,
    is_permission_pending: bool,
    is_connecting: bool,
    has_queued_messages: bool,
    has_harness_background_task: bool,
) -> str | None:
    """What a chat is in the middle of that a restart would cut short, in plain words; None when it is idle.

    Idle needs the harness to have ended its turn (WAITING, with no ``active`` turn marker), not just a
    transcript that reads idle: between an assistant message and the tool call after it the transcript
    shows no turn in flight. The marker covers a turn the observe-reported lifecycle has not caught up with.

    A turn that ended on the harness's own background work (RUNNING_BACKGROUND, or a harness task marker
    from a chat on an older turn-end hook, which reports WAITING) is not idle either: that work dies with
    the process and nothing reports it. A ``run_in_background.py`` command does not count: its runner
    outlives the restart and sends the chat the command's report.
    """
    if is_permission_pending:
        return "waiting on a dialog"
    if is_connecting:
        return "receiving a message"
    if has_queued_messages:
        return "holding queued messages"
    if (
        lifecycle_state not in (WAITING_LIFECYCLE_STATE, BACKGROUND_LIFECYCLE_STATE)
        or is_active_marker_present
        or (activity_state is not None and is_working_activity_state(activity_state))
    ):
        return "working"
    if lifecycle_state == BACKGROUND_LIFECYCLE_STATE or has_harness_background_task:
        return "waiting on background work"
    return None


@pure
def background_task_snapshot(task: BackgroundTask) -> BackgroundTaskSnapshot:
    return BackgroundTaskSnapshot(
        id=task.id,
        source=task.source,
        harness=task.harness,
        kind=task.kind,
        description=task.description,
        started_at=task.started_at,
    )


class AgentBusyState(FrozenModel):
    """Whether one agent will resume on its own, as the agent listing reports it."""

    chat_id: ChatId = Field(description="The chat the agent belongs to")
    is_busy: bool = Field(description="A turn is in flight, or the agent runs a chat with a pending background task")
    background_tasks: tuple[BackgroundTask, ...] = Field(
        description="The chat's pending tasks, oldest first; empty unless the agent is the chat's active agent"
    )


class _FinishedTasksAwaitingTurn(FrozenModel):
    """Harness tasks the transcript reported over while no turn was in flight, held for the turn their notice starts."""

    harness: HarnessType = Field(description="The harness whose markers they are")
    task_ids: tuple[str, ...] = Field(description="The finished tasks, in the order the transcript reported them")
    passes_left: int = Field(
        description="Background-task poller passes still to wait for that turn before removing them anyway"
    )


def _monotonic_to_epoch(monotonic_at: float, now: float) -> float:
    """The epoch time of a past ``time.monotonic()`` reading, given the epoch time now."""
    return now - (time.monotonic() - monotonic_at)


@pure
def _is_current_compaction_event(event: dict[str, Any], now: float, pending_requested_at: float | None) -> bool:
    """Whether a compacted event can be the end of the compaction in progress.

    An event without a readable timestamp counts: it was just parsed, so it is new.
    """
    event_at = parse_iso_timestamp_to_epoch(event.get("timestamp"))
    if event_at is None:
        return True
    if now - event_at > PENDING_COMPACTION_TIMEOUT_SECONDS:
        return False
    return pending_requested_at is None or event_at >= pending_requested_at


@pure
def is_sign_in_failure(event: dict[str, Any]) -> bool:
    return event.get("type") == "assistant_message" and event.get("is_auth_error") is True


@pure
def is_usage_limit_failure(event: dict[str, Any]) -> bool:
    return event.get("type") == "assistant_message" and event.get("api_error_kind") == USAGE_LIMIT_KIND


@pure
def _unanswered_tail(
    events: list[dict[str, Any]], is_failure: Callable[[dict[str, Any]], bool]
) -> list[dict[str, Any]]:
    """Everything after the agent's last reply that was not a failure of ``is_failure``'s family."""
    tail_start = next(
        (
            index + 1
            for index in reversed(range(len(events)))
            if events[index].get("type") == "assistant_message" and not is_failure(events[index])
        ),
        0,
    )
    return events[tail_start:]


@pure
def last_unanswered_failure_id(
    events: list[dict[str, Any]], is_failure: Callable[[dict[str, Any]], bool]
) -> str | None:
    """The event id of the latest failure of the family since the agent's last other reply; None when there is none."""
    failures = [event for event in _unanswered_tail(events, is_failure) if event.get("type") == "assistant_message"]
    return str(failures[-1].get("event_id")) if failures else None


@pure
def user_turns_refused_by_usage_limit(events: list[dict[str, Any]], failed_event_id: str) -> tuple[str, ...]:
    """``user_turns_refused`` for a usage limit, while the failure ``failed_event_id`` is still the latest one: once
    a later usage-limit failure answered something the user sent since, that one's retry is the user's to arm."""
    if last_unanswered_failure_id(events, is_usage_limit_failure) != failed_event_id:
        return ()
    return user_turns_refused(events, is_usage_limit_failure)


@pure
def user_turns_refused(events: list[dict[str, Any]], is_failure: Callable[[dict[str, Any]], bool]) -> tuple[str, ...]:
    """The user turns a failure of ``is_failure``'s family left unanswered at the end of the transcript, oldest
    first, each as it was sent (machine context included).

    The unanswered tail is everything after the agent's last reply that was not such a failure. Its user
    turns are the refused ones when it holds such a failure and none of them was sent after the latest one.
    A turn the agent had already worked on before it failed is not in the tail, so it is not sent
    again (that could repeat what the agent did), and a turn sent after the failure means the user has
    taken it from there.

    "After" goes by timestamp where both events have one: claude writes the auth error into its
    transcript ahead of the turn it refused, so their order says nothing about which came first.

    A message typed again after an earlier failure of the tail is one message, so each text is sent once.
    """
    tail = _unanswered_tail(events, is_failure)
    error_indices = [index for index, event in enumerate(tail) if event.get("type") == "assistant_message"]
    if not error_indices:
        return ()
    last_error_index = error_indices[-1]
    refused_at = parse_iso_timestamp_to_epoch(tail[last_error_index].get("timestamp"))
    refused: list[str] = []
    for index, event in enumerate(tail):
        if not is_genuine_user_turn(event):
            continue
        sent_at = parse_iso_timestamp_to_epoch(event.get("timestamp"))
        is_sent_since = (
            sent_at > refused_at if sent_at is not None and refused_at is not None else index > last_error_index
        )
        if is_sent_since:
            return ()
        refused.append(str(event.get("content") or ""))
    return tuple(dict.fromkeys(text for text in refused if text.strip()))


@pure
def _is_user_message_saying(event: dict[str, Any], text: str) -> bool:
    return event.get("type") == "user_message" and str(event.get("content") or "").strip() == text.strip()


@pure
def _ids_of_user_turns_saying(events: list[dict[str, Any]], text: str) -> frozenset[str | None]:
    return frozenset(
        event.get("event_id")
        for event in events
        if is_genuine_user_turn(event) and _is_user_message_saying(event, text)
    )


@pure
def _has_new_user_turn_saying(events: list[dict[str, Any]], text: str, seen_ids: frozenset[str | None]) -> bool:
    """Whether the events hold a user turn saying ``text`` that is not one of ``seen_ids``. Matched by id rather
    than by count, so an earlier turn with the same text dropping out of a tail window does not hide a new one."""
    return not _ids_of_user_turns_saying(events, text) <= seen_ids


@pure
def _filed_permission_request_id(event: Mapping[str, Any]) -> str | None:
    """The id of the permission request an event files: a tool result carrying the gateway's echoed
    ``permission_request`` object, the field the request's card is drawn from. None for any other event."""
    filed = event.get("permission_request")
    if not isinstance(filed, dict):
        return None
    request_id = filed.get("request_id")
    return request_id if isinstance(request_id, str) else None


@pure
def _is_person_agent_chat(agent: AgentStateItem) -> bool:
    """Whether a listed chat on ``agent`` is one a person talks to an agent in: no agent started it, and it is
    not a room."""
    return agent.labels.get(AGENT_CREATED_LABEL_KEY) != "true" and agent.harness is not HarnessType.ROOM


@pure
def _has_user_turn_since(events: list[dict[str, Any]], since: float) -> bool:
    """Whether one of the events is a user turn timestamped at or after ``since`` (epoch seconds).

    A turn with no readable timestamp does not count: it could be an old one replayed.
    """
    for event in events:
        if not is_genuine_user_turn(event):
            continue
        event_at = parse_iso_timestamp_to_epoch(event.get("timestamp"))
        if event_at is not None and event_at >= since:
            return True
    return False


@pure
def _latest_event_epoch(events: list[dict[str, Any]], now: float) -> float:
    event_times = [parse_iso_timestamp_to_epoch(event.get("timestamp")) for event in events]
    return max((event_at for event_at in event_times if event_at is not None), default=now)


class _LiveCompaction(FrozenModel):
    """The compaction signals live for an agent at one read."""

    marker_cause: CompactionCause | None = Field(description="The cause behind a fresh compacting marker, else None")
    pending_cause: CompactionCause | None = Field(description="The cause of the chat's live request, else None")


def _read_last_compaction_cause(state_dir: Path, record_filename: str | None, now: float) -> CompactionCause | None:
    """The cause the harness's completion record names, or None when it writes none, is old, or does not say."""
    if record_filename is None:
        return None
    record = read_compaction_signal(state_dir / record_filename, now)
    if record is None or now - record.written_at > LAST_COMPACTION_RECORD_MAX_AGE_SECONDS:
        return None
    return cause_of_last_compaction(record.trigger)


def _read_mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


class _ResolvedChat(FrozenModel):
    """A chat id resolved against the records and the own-chat rule: its members and the agent it runs on."""

    chat_id: ChatId = Field(description="The chat's id")
    member_agent_ids: tuple[str, ...] = Field(description="Every agent of the chat, in order")
    active_agent_id: str | None = Field(
        description="The agent the chat runs on; while converging with the successor not yet made, the retiring "
        "agent stands in so the chat keeps listing and reading; None while it has none"
    )
    record: ChatRecord | None = Field(description="The chat's record, or None for a chat that is its one agent")

    @property
    def handoff(self) -> ChatHandoffRecord | None:
        return None if self.record is None else self.record.handoff

    @property
    def transition(self) -> ChatHandoffRecord | ChatRebindRecord | None:
        """The switch in progress, a handoff or a rebind, or None."""
        return None if self.record is None else self.record.converging


@pure
def _stand_in_active_agent_id(record: ChatRecord) -> str | None:
    """The agent a record's chat is read from: its active agent, else the retiring one while it converges."""
    active = record.active_entry
    if active is not None:
        return active.agent_id
    return record.agents[-1].agent_id if record.handoff is not None else None


def _lane_of_account_label(account_label: str) -> str:
    """The lane of the account an agent's ``account`` label names, or '' when the label is empty or the
    account has been deleted since the agent was created (the lane is then unknown)."""
    if not account_label:
        return ""
    try:
        return resolve_account(account_label).lane
    except AccountError as e:
        _loguru_logger.debug("Recorded no lane for account {}: {}", account_label, e)
        return ""


def _record_mru(account_id: str) -> None:
    """Record ``account_id``, the account a chat was just created on or is switching to, as the most recently
    used account: the one the next launch that names no account picks when no default is pinned. A switch the
    user later cancels leaves it recorded. Best-effort: the mru is a convenience, so a store that refuses is
    logged, not raised."""
    try:
        set_mru(account_id)
    except AccountError as e:
        _loguru_logger.warning("Could not record {} as most-recently-used: {}", account_id, e)


class _SwitchTarget(FrozenModel):
    """Where a switch moves a chat to: an account, with the harness its lane runs, or a room (no account); and the
    label the picker shows."""

    account: Account | None = Field(description="The signed-in account the chat moves to; None for a room")
    harness: HarnessType = Field(description="The harness the account's lane runs, or the room harness")
    label: str = Field(description="The target as the picker shows it, for the page's words and the 409s")

    @property
    def account_id(self) -> str:
        return self.account.id if self.account is not None else ""

    @property
    def lane(self) -> str:
        return self.account.lane if self.account is not None else ""


# How many finished agents' usage shares the app keeps counted; the oldest is counted again when needed.
_MAX_FINISHED_SEGMENT_USAGE: Final[int] = 256


class AccountSwitchNote(FrozenModel):
    """A switch of account this app made itself: where it relabeled the agent to, and when."""

    account_id: str | None = Field(description="The account the agent was relabeled to")
    switched_at: float = Field(description="When this app relabeled it (epoch seconds)")


class _AccountView(FrozenModel):
    """An account as the usage panel shows it, read from the accounts index and the account's credential."""

    name: str | None = Field(description="Its name as the index gives it; None when the index lacks it")
    billing: BillingKind | None = Field(description="How it is paid for; None when not known")


class _FinishedUsageRead(FrozenModel):
    """A finished agent whose share of its chat's usage is still to be counted, and the live agent whose chat's
    running totals wait on it."""

    segment: ChatSegmentInfo = Field(description="The finished agent, as its chat's transcript reads it")
    live_agent_id: str = Field(description="The chat's live agent, whose totals are recounted once the share is in")


def _finished_usage_key(segment: ChatSegmentInfo) -> tuple[str, str | None]:
    """What a finished agent's share of its chat's usage is cached and queued by: its id and when it ended."""
    return (segment.agent.id, segment.ended_at.isoformat() if segment.ended_at is not None else None)


def _own_limits_key(agent_id: str) -> str:
    """Where an agent with no account label keeps its plan limits: under its own id, not shared with any chat."""
    return f"agent:{agent_id}"


def _resolve_switch_target(account_id: str, kind: ChatKind) -> _SwitchTarget:
    """Where a switch moves the chat: the account it names, or a room (the multiplayer spec, section 7.6).
    Raises ``HandoffError`` when the account is unknown or on a lane this build lacks, or when a room is named
    beside an account."""
    if kind is ChatKind.ROOM:
        if account_id:
            raise HandoffError("A switch to a room names no account")
        return _SwitchTarget(account=None, harness=HarnessType.ROOM, label=HARNESS_LABEL[HarnessType.ROOM])
    try:
        account = resolve_account(account_id)
    except AccountError as e:
        raise HandoffError(str(e), e.user_facing_message, is_routine=e.is_routine) from e
    harness = harness_for(account)
    if harness is None:
        raise HandoffError(
            f"Account {account_id} is on a lane this build does not have",
            AccountLaneUnavailableError.user_facing_message,
            is_routine=AccountLaneUnavailableError.is_routine,
        )
    # Numbered among the accounts on lanes this build has, so the lane check comes first.
    try:
        label = account_label_for(account_id)
    except AccountError as e:
        raise HandoffError(str(e), e.user_facing_message, is_routine=e.is_routine) from e
    return _SwitchTarget(account=account, harness=harness, label=label)


@pure
def _transition_state_of(record: ChatRecord | None) -> HandoffState | None:
    """The switch in progress as the wire carries it (one shape for a handoff and a rebind), or None."""
    transition = None if record is None else record.converging
    if transition is None:
        return None
    # The confirming message leads the list for as long as the switch lasts: a handoff folds it
    # into the successor's prompt, a rebind delivers it first, and either way the page keeps
    # showing it until its turn appears in the transcript. A switch made with nothing to say
    # (a fresh start picked from the provider menu) has no confirming message to show. The
    # other held sends stay listed the same way once the switch has delivered them; any of
    # them, the confirming message included, that did not land has no turn to wait for.
    others = transition.shown_sends_after_trigger()
    trigger = (
        (
            _held_send_snapshot(
                transition.trigger_message_id,
                transition.trigger_text,
                is_delivered=transition.is_delivered(transition.trigger_message_id),
            ),
        )
        if transition.is_trigger_listed()
        else ()
    )
    return HandoffState(
        kind=TransitionKind.REBIND if isinstance(transition, ChatRebindRecord) else TransitionKind.HANDOFF,
        phase=transition.phase,
        started_at=transition.started_at,
        target_lane=transition.target_lane,
        target_account_id=transition.target_account_id,
        target_harness=transition.target_harness,
        target_label=_target_label_of(transition),
        held_sends=(
            *trigger,
            *(
                _held_send_snapshot(held.message_id, held.text, is_delivered=transition.is_delivered(held.message_id))
                for held in others
            ),
        ),
        model_pick=transition.model_pick,
        error=transition.error,
        failed_step=transition.failed_step,
        is_fresh_start=isinstance(transition, ChatHandoffRecord) and transition.is_fresh_start,
        has_landed=_has_landed(record),
    )


@pure
def _held_send_snapshot(message_id: str, delivered_text: str, is_delivered: bool) -> HeldSendSnapshot:
    """One held send on the wire: the words behind the author prefix a non-owner's send carries (the record keeps the
    delivered text for the agent), with the render decision they would get in the transcript."""
    words = split_author_prefix(delivered_text)[1]
    return _with_display_decision(
        HeldSendSnapshot(message_id=message_id, text=words, is_delivered=is_delivered), classify_user_message(words)
    )


@pure
def _has_landed(record: ChatRecord | None) -> bool:
    """Whether the chat's handoff has made its successor the chat's agent and only delivers to it now."""
    handoff = None if record is None else record.handoff
    if record is None or handoff is None or handoff.phase is not HandoffPhase.SWITCHING:
        return False
    return record.agents[-1].agent_id == handoff.next_agent_id


@pure
def _target_label_of(transition: ChatHandoffRecord | ChatRebindRecord) -> str:
    """What the page and the 409s name a switch's destination by: the harness for a handoff, the account for a rebind."""
    if isinstance(transition, ChatRebindRecord):
        return transition.target_label
    return HARNESS_LABEL[transition.target_harness]


@pure
def _converging_detail_of(transition: ChatHandoffRecord | ChatRebindRecord) -> str:
    """The 409's ``detail`` for a chat converging on ``transition``."""
    return converging_detail(transition.phase, _target_label_of(transition))


@pure
def workers_on_account(
    agents: Iterable[AgentStateItem], lead_ids: Collection[str], account_id: str
) -> tuple[str, ...]:
    """The sorted names of the workers whose ``lead_agent`` is one of ``lead_ids`` and that run on ``account_id``.

    A worker stopped on purpose, or an archived member of its own chat (each carries ``archived_at``), is left
    out: neither is expected to run again.
    """
    if not account_id:
        return ()
    return tuple(
        sorted(
            agent.name
            for agent in agents
            if agent.labels.get(AGENT_CREATED_LABEL_KEY) == "true"
            and agent.labels.get(LEAD_AGENT_LABEL) in lead_ids
            and not agent.labels.get(ARCHIVED_AT_LABEL_KEY)
            and account_id_of(agent.harness, agent.labels) == account_id
        )
    )


def switch_account_label(account_id: str) -> str:
    """The label the picker shows for the account a chat moved off, a plain stand-in for an account it no longer
    lists (signed out since), or "no account" for an agent that ran on none (a room)."""
    if not account_id:
        return _NO_ACCOUNT_LABEL
    try:
        return account_label_for(account_id)
    except AccountError:
        return _UNLISTED_ACCOUNT_LABEL


class _SuccessorShape(FrozenModel):
    """What a handoff's successor takes from the agent it replaces beyond the chat itself."""

    create_template: CreateTemplate = Field(description="The role template the successor is built from")
    labels: tuple[str, ...] = Field(description="``KEY=VALUE`` labels of the retiring agent it carries over")
    work_dir: str | None = Field(description="Where it runs in place; None for the shared work dir")


@pure
def _successor_shape_of(agent_state: AgentStateItem) -> _SuccessorShape:
    """A chat's successor is a chat; a worker's is built from the worker template, with the worker's launch labels,
    in the worker's own worktree, so it stays the same lead's worker on the same branch."""
    if agent_state.labels.get(AGENT_CREATED_LABEL_KEY) != "true":
        return _SuccessorShape(create_template=CreateTemplate.CHAT, labels=(), work_dir=None)
    return _SuccessorShape(
        create_template=CreateTemplate.WORKER,
        labels=tuple(
            f"{key}={agent_state.labels[key]}" for key in WORKER_LAUNCH_LABEL_KEYS if key in agent_state.labels
        ),
        work_dir=agent_state.work_dir,
    )


def is_rebind_target(agent_state: AgentStateItem, target: _SwitchTarget) -> bool:
    """Whether a switch to ``target`` keeps the agent (a rebind, spec 6) rather than replacing it (a handoff).

    The same harness and the same lane: two lanes can share a harness (Opencode Go and
    OpenRouter both run on pi) with different model sets, and a rebind keeps the model settings
    (principle 24), so only a same-lane account can take the agent as it is. A harness that
    cannot be rebound falls back to a handoff, and so does a room, which has no account.
    """
    if target.account is None or agent_state.harness is not target.harness or not is_rebind_supported(target.harness):
        return False
    return _lane_of_account_label(account_id_of(agent_state.harness, agent_state.labels) or "") == target.account.lane


@pure
def _is_rebind_retry_target(rebind: ChatRebindRecord, target: _SwitchTarget) -> bool:
    """Whether a failed rebind may be retried on ``target``: an account of the lane the rebind runs on.

    Read off the record rather than the agent's ``account`` label: the relabel runs before the
    start, so after a failed start the label names the failed target, which the user may have
    signed out since; the record's target lane is the agent's own (a rebind is only opened for
    a same-lane target) and does not dangle.
    """
    if (
        target.account is None
        or target.harness is not rebind.target_harness
        or not is_rebind_supported(target.harness)
    ):
        return False
    return target.account.lane == rebind.target_lane


@pure
def _converging_status(phase: HandoffPhase) -> ChatStatus:
    """A converging chat is ``working`` whatever its agent does, and ``error`` once the start failed (spec 5.4)."""
    return ChatStatus.ERROR if phase is HandoffPhase.FAILED else ChatStatus.WORKING


@pure
def _status_as_listed(chat: _ResolvedChat, status_of_active_agent: ChatStatus) -> ChatStatus:
    """A chat's status as the chat list reports it: a converging chat's until its switch has landed, else its active
    agent's."""
    transition = chat.transition
    if transition is not None and not _has_landed(chat.record):
        return _converging_status(transition.phase)
    return status_of_active_agent


@pure
def _is_active_agent_busy(agent: AgentStateItem, has_background_task: bool) -> bool:
    return resolve_is_busy(
        activity_state=agent.activity_state,
        is_turn_closing=agent.is_turn_closing,
        lifecycle_state=agent.state,
        has_background_task=has_background_task,
    )


@pure
def _status_of_active_agent(
    agent: AgentStateItem, is_permission_pending: bool, is_busy: bool, is_interrupted: bool
) -> ChatStatus:
    """A chat's status from its active agent alone, before a switch in flight is taken into account
    (``_status_as_listed``): the one derivation, for the chat list and for whatever acts on a chat's status."""
    return chat_status_for_agent(
        agent.state, agent.activity_state, is_permission_pending, is_busy, agent.is_turn_closing, is_interrupted
    )


@pure
def chat_snapshot_for_active_agent(
    agent: AgentStateItem,
    chat: _ResolvedChat,
    is_permission_pending: bool,
    shoulder_tap_available: bool,
    is_connecting: bool,
    is_waking_up: bool,
    is_resending_after_sign_in: bool,
    limit_retry: ArmedLimitRetry | None,
    last_messaged_at: float | None,
    last_replied_at: float | None,
    background_tasks: tuple[BackgroundTask, ...],
    compaction_cause: CompactionCause | None,
    is_interrupted: bool,
) -> ChatSnapshot:
    """The snapshot of a chat from the agent it runs on.

    ``project`` and the title are lifted out of the labels because they are what the
    workspace UI reads on every chat it lists: the project the chat was created in (mngr
    propagates the label to the agent's own children), and the name the user typed, whose
    canonical form is the mngr ``name`` the chat is still addressed by in mngr's own terms.
    While the chat converges, the name pair comes from its handoff entry: the agent standing
    in may already carry its archival name.
    """
    handoff = chat.handoff
    is_busy = _is_active_agent_busy(agent, bool(background_tasks))
    return ChatSnapshot(
        chat_id=chat.chat_id,
        kind=chat_kind_of(agent.harness),
        title=handoff.chat_title if handoff is not None else (agent.labels.get("display_name") or agent.name),
        name=handoff.chat_name if handoff is not None else agent.name,
        project=agent.labels.get("project"),
        status=_status_as_listed(chat, _status_of_active_agent(agent, is_permission_pending, is_busy, is_interrupted)),
        labels=agent.labels,
        agent_ids=chat.member_agent_ids,
        handoff=_transition_state_of(chat.record),
        active_agent=ActiveAgentSnapshot(
            agent_id=agent.id,
            name=agent.name,
            harness=agent.harness,
            account_id=account_id_of(agent.harness, agent.labels),
            state=agent.state,
            activity_state=agent.activity_state,
            # The manager keeps a cause until the compaction's event arrives, which can be after
            # the agent has left COMPACTING.
            compaction_cause=compaction_cause if agent.activity_state == ActivityState.COMPACTING else None,
            running_tool_call=agent.running_tool_call,
            model_choice=agent.model_choice,
            usage=agent.usage,
            usage_totals=agent.usage_totals,
            queued_messages=agent.queued_messages,
            shoulder_tap_available=shoulder_tap_available,
            is_connecting=is_connecting,
            is_waking_up=is_waking_up,
            is_resending_after_sign_in=is_resending_after_sign_in,
            limit_retry=limit_retry if limit_retry is not None and limit_retry.agent_id == agent.id else None,
            is_busy=is_busy,
            background_tasks=tuple(background_task_snapshot(task) for task in background_tasks),
            is_interrupted=is_interrupted,
        ),
        last_messaged_at=last_messaged_at,
        last_active_at=max(
            (stamp for stamp in (last_messaged_at, last_replied_at) if stamp is not None), default=None
        ),
    )


@pure
def is_primary_agent(agent: AgentStateItem) -> bool:
    return agent.labels.get("is_primary") == "true"


@pure
def agent_kind(labels: Mapping[str, str], harness: HarnessType) -> AgentKind:
    """What an agent is, from its labels and harness: the services agent, a worker, a room's reader, or a chat's."""
    if labels.get("is_primary") == "true":
        return AgentKind.PRIMARY
    if labels.get(AGENT_CREATED_LABEL_KEY) == "true":
        return AgentKind.WORKER
    if harness is HarnessType.ROOM:
        return AgentKind.ROOM
    return AgentKind.CHAT


class _CreatedAgentAwaitingObserve(FrozenModel):
    """An agent this server created, held in the tracked view until the observe stream reports it."""

    agent: AgentStateItem = Field(frozen=True, description="The agent as its create left it")
    snapshots_without_it: int = Field(
        default=0, frozen=True, description="Full snapshots that have arrived without this agent"
    )

    @property
    def is_still_awaited(self) -> bool:
        return self.snapshots_without_it < FULL_SNAPSHOTS_BEFORE_A_CREATED_AGENT_IS_LET_GO

    @pure
    def after_a_snapshot_without_it(self) -> "_CreatedAgentAwaitingObserve":
        return self.model_copy_update(to_update(self.field_ref().snapshots_without_it, self.snapshots_without_it + 1))


class _CreationSettlement(MutableModel):
    """How a chat's ``mngr create`` ended, left by its creation thread for whoever waits on the create."""

    model_config = {"arbitrary_types_allowed": True}

    settled: threading.Event = Field(
        default_factory=threading.Event, description="Set once the creation thread has settled the chat"
    )
    error: str | None = Field(default=None, description="Why the create made no chat; None when it made one")
    is_first_message_delivered: bool = Field(
        default=False, description="Whether the first message of a chat that was created reached its agent"
    )


class _RunningRecurrenceCall(FrozenModel):
    """A call of ``new_recurrence`` that this process runs, from its admission until it has ended: one that started a
    recurrence holds the key until its work after the commit has returned, although it answers at the commit. What
    a call leaves unfinished is not kept here: it is in the pointer file, the record and mngr, for the settle."""

    model_config = {"arbitrary_types_allowed": True}

    request_id: str | None = Field(
        description="The caller's id for the call, by which a repeat of it is known; None for the start's archival of "
        "what a key's chat owes, which holds the key for no caller"
    )
    answer: Future[RecurrenceAnswer] = Field(description="Where the call's answer lands, for every caller of it")


class _RecurrenceSettle(FrozenModel):
    """A settle of a call in flight on a key that no call of this process runs: an earlier process's, one whose
    thread died, or one this process answered and could not finish. It holds the key from its claim until it
    lets go."""

    model_config = {"arbitrary_types_allowed": True}

    key: RecurringChatKey = Field(description="The key whose call it settles")
    in_flight: RecurrenceCallInFlight = Field(description="The call it settles, as the key's entry named it")
    running: _RunningRecurrenceCall = Field(
        description="The settle's registration as the key's running call, through which the closes a commit reaches "
        "find the key"
    )
    done: Future[RecurrenceRefused | None] = Field(
        description="Resolved once the settle has let go of the key: with the refusal the key's calls get while it "
        "cannot read what the call left, else with None"
    )


class _CallLeftInFlightRead(FrozenModel):
    """What a settle read of its call: what decides how the settle ends the call, and what that ending acts on."""

    findings: LeftInFlightFindings = Field(description="What decides the row")
    chat_id: ChatId = Field(description="The key's chat")
    recurrence: int = Field(description="The recurrence the key's entry is on")
    handoff: ChatHandoffRecord | None = Field(
        description="The call's replacement: the record's, or, when the record lists the next agent and was cleared "
        "of it, one rebuilt from the record; None when neither is there"
    )
    previous: ChatAgentEntry | None = Field(
        description="The previous agent's entry on the record, with the replacement"
    )
    previous_name: str | None = Field(description="The previous agent's name, when mngr lists it")
    opening_taken_at: datetime | None = Field(
        description="When the next agent took the opening message, by ``opening_taken_at``; None when it has not"
    )


class _RecurrenceAdmission(FrozenModel):
    """What one call of ``new_recurrence`` is to do once the lock is released."""

    model_config = {"arbitrary_types_allowed": True}

    answer: Future[RecurrenceAnswer] = Field(
        description="Where the call's answer lands; resolved already when the call was answered at once"
    )
    chat_id_to_create: ChatId | None = Field(
        description="The id minted for the chat a new call creates, whose steps have still to be started; else None"
    )
    replacement: RecurrenceReplacement | None = Field(
        default=None,
        description="A new call that replaces its chat's agent, whose steps have still to be started; else None",
    )


@pure
def _ended_agents_left_unarchived(
    record: ChatRecord, agents: Mapping[str, AgentStateItem]
) -> tuple[tuple[ChatAgentEntry, str, str], ...]:
    """Each agent the record lists as ended that mngr still lists without its archival name and labels, with that
    name and the title its archival display name is made from, which the agent still carries. The last agent
    of a record that carries a switch is left out: the switch has not appended its next agent, and either finishes
    the archival itself or undoes the agent's ending."""
    unarchived: list[tuple[ChatAgentEntry, str, str]] = []
    for ended in record.agents:
        state = agents.get(ended.agent_id)
        if ended.ended_at is None or is_seed_entry(ended) or state is None:
            continue
        if record.converging is not None and ended is record.agents[-1]:
            continue
        archival_name = archival_name_of(ended, state.name)
        if state.name != archival_name or ARCHIVED_AT_LABEL_KEY not in state.labels:
            unarchived.append((ended, archival_name, state.labels.get("display_name") or state.name))
    return tuple(unarchived)


def _end_unstarted_recurrence_call(running: _RunningRecurrenceCall, ending: UnstartedRecurrenceEnding) -> None:
    """Tell every caller of a call that started no recurrence how it ended."""
    match ending:
        case RecurrenceFailed():
            running.answer.set_result(ending)
        case RecurrenceInterruptedError():
            running.answer.set_exception(ending)
        case _ as unreachable:
            assert_never(unreachable)


@pure
def _move_started_at(
    noted_switch: AccountSwitchNote | None,
    account_id: str | None,
    history: Sequence[CostBaseline],
    now: float,
) -> float:
    """When the agent moved to ``account_id``: the time this app noted for the switch it made there, else ``now``,
    when the move is seen. A note for another account, or older than a move the history already holds, is another
    move's and is ignored."""
    if noted_switch is None or noted_switch.account_id != account_id:
        return now
    latest_start = max((entry.started_at for entry in history if entry.started_at is not None), default=None)
    if latest_start is not None and noted_switch.switched_at < latest_start:
        return now
    return noted_switch.switched_at


def _account_refusal_of(
    replacement_account: Account | RecurrenceRefused | None, harness: HarnessType | None
) -> RecurrenceRefused | None:
    """Why the account the next agent would run on cannot run it, or None when it can: refused as it resolved, or on
    a lane this build does not have."""
    if isinstance(replacement_account, RecurrenceRefused):
        return replacement_account
    if replacement_account is not None and harness is None:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE,
            detail=f"Account {replacement_account.id} is on a lane this chat app does not have",
        )
    return None


def _answered_at_once(answer: RecurrenceAnswer) -> _RecurrenceAdmission:
    """The admission of a call that starts nothing: refused, or answered before."""
    resolved: Future[RecurrenceAnswer] = Future()
    resolved.set_result(answer)
    return _RecurrenceAdmission(answer=resolved, chat_id_to_create=None)


class _RecentRename(FrozenModel):
    """Renames this server made of one agent that the observe stream has not reported yet.

    The stream can deliver a snapshot it read before a rename after the rename has returned, which would put the
    old name back for seconds.
    """

    stale_names: tuple[tuple[str, str | None], ...] = Field(
        frozen=True, description="The (true name, display_name label) pairs the agent had before, oldest first"
    )
    new_name: str = Field(frozen=True, description="The true name the latest rename gave it")
    new_display_name: str = Field(frozen=True, description="The display_name label the latest rename gave it")


@pure
def _observed_with_recent_rename(observed: AgentStateItem, rename: _RecentRename) -> tuple[AgentStateItem, bool]:
    """The agent as the chat app shows it after ``observed`` arrives, and whether the rename is still unreported.

    A snapshot carrying a name the agent had before the rename predates it and gets the new name; one carrying the
    new name reports the rename; one carrying any other name was renamed since, by someone else, and stands.
    """
    observed_names = (observed.name, observed.labels.get("display_name"))
    if observed_names == (rename.new_name, rename.new_display_name) or observed_names not in rename.stale_names:
        return observed, False
    renamed = observed.model_copy_update(
        to_update(observed.field_ref().name, rename.new_name),
        to_update(observed.field_ref().labels, {**observed.labels, "display_name": rename.new_display_name}),
    )
    return renamed, True


class _AwaitedChat(FrozenModel):
    """One chat a room's mention asked and has not heard back from, and when it was asked."""

    chat_id: ChatId = Field(description="The chat the mention was sent to")
    since: float = Field(description="When the mention was sent (``time.monotonic()``)")


class FirstMessage(FrozenModel):
    """A new chat's first message when it follows the create rather than riding it: handed to the agent through
    the send path once the create has landed, under the id the sender's annotation carries."""

    model_config = {"arbitrary_types_allowed": True}

    text: str = Field(description="The message, verbatim")
    message_id: str = Field(description="The send's id, which the annotation that names its sender is keyed by")
    on_delivered: Callable[[ChatId, str], None] | None = Field(
        default=None,
        description="Told the chat and the message id once the send landed, for what a landed send does next "
        "(a room's mentions)",
    )


class _UnrecordedSend(FrozenModel):
    """A message mngr delivered to an agent whose transcript may not hold it yet."""

    text: str = Field(frozen=True, description="The message as it was sent")
    sent_after: float = Field(
        frozen=True,
        description="A wall-clock time (epoch seconds) before it was sent, to set against the transcript's",
    )
    sent_at: float = Field(frozen=True, description="When it was delivered (monotonic seconds)")
    is_resend: bool = Field(frozen=True, description="Whether it was itself sent again after a process exit")


@pure
def _sends_the_transcript_does_not_hold(
    events: list[dict[str, Any]], sends: Sequence[_UnrecordedSend]
) -> list[_UnrecordedSend]:
    """The ``sends`` sent after the transcript's last user message was recorded.

    A harness writes down the messages it takes in the order it took them, so a user message recorded after a send
    means the send was written down too, in whatever words the harness recorded it (a bash-mode command, a notice,
    several queued messages merged into one turn). A user message with no timestamp cannot be placed and counts as
    recorded after every send, so a message is never sent twice on a reading that cannot tell.
    """
    recorded_times = [
        parse_iso_timestamp_to_epoch(event.get("timestamp")) for event in events if event.get("type") == "user_message"
    ]
    if any(recorded_at is None for recorded_at in recorded_times):
        return []
    last_recorded_at = max((recorded_at for recorded_at in recorded_times if recorded_at is not None), default=None)
    return [send for send in sends if last_recorded_at is None or last_recorded_at < send.sent_after]


class HandoffCapabilities(FrozenModel):
    """What a handoff (and a resend of the chat app's own) needs from the app state and the routes, bound by the
    composition root."""

    model_config = {"arbitrary_types_allowed": True}

    # The agent's watcher, built if need be: the summary wait and the resends read its transcript through it.
    ensure_watcher: Callable[[AgentInfo], TranscriptReader]
    # The stop button's path: interrupt the turn and return the queue as one block.
    drain_to_composer: Callable[[AgentInfo], str]
    # The message route's send, revival included; raises ``SendFailedError`` like it.
    deliver: Callable[[AgentInfo, str, str], SendOutcome]


def _assert_special_kinds_declared(harness: HarnessType, events: list[dict[str, Any]]) -> None:
    """Fail fast when a harness emits a ``special`` kind it never declared.

    ``HarnessSpec.special_kinds`` is the harness's statement of which turn markers its
    parser can produce; ``events.py`` calls an undeclared kind a bug. This is the one
    funnel every harness's events pass through, so checking here is what makes that
    statement enforced rather than documentation. Cheap: only ``special`` events are
    looked at, and the declaration is a frozenset.
    """
    declared = get_harness_spec(harness).special_kinds
    for event in events:
        if event.get("type") != SPECIAL_EVENT_TYPE:
            continue
        kind = event.get("kind")
        if kind not in {k.value for k in declared}:
            raise AssertionError(
                f"{harness.value} emitted undeclared special kind {kind!r} (declared: {sorted(k.value for k in declared)})"
            )


class AgentManager:
    """The chat app's model of its chats and the agents behind them.

    Its chat-level duties (the ``chat-level`` sections below) are what the pages, the shell,
    and the loopback callers see: naming, provisional chats, the chat snapshots and their
    broadcast, presence and message stamps, and the create/destroy/stop/rename verbs. Its
    agent-level duties are how those are kept true: the event file the workspace's
    ``agent-observer`` program (``mngr observe``) writes, the mngr commands, and the
    per-agent trackers, sessions, and model watchers. The two are joined by the chat records
    (``chat_records.py``): a chat that has had a handoff has a record naming its agents in
    order, and every other agent is a chat of its own (the own-chat rule), so
    ``_resolve_chat_locked`` and ``_chat_id_of_agent_locked`` are how one side crosses into the
    other.
    """

    _broadcaster: WebSocketBroadcaster
    _messenger: MngrMessenger
    _lock: threading.Lock
    # Notified, under ``_lock``, whenever a chat record is written or dropped: what a wait on a chat's switch waits on.
    _records_changed: threading.Condition
    # Held across an idle compaction toggle's file write and its ``mngr label``, so two quick
    # toggles cannot finish their relabels out of order and leave the label contradicting the file.
    _autocompact_toggle_lock: threading.Lock
    # The live view of observed agents keyed by id, folded from the observe
    # stream: an AGENTS_FULL_STATE snapshot rebuilds it wholesale, an AGENT_STATE
    # upserts one agent, and an AGENT_REMOVED drops one. ``_agents`` /
    # ``_match_by_agent_id`` are rebuilt from it after each event, and its
    # before/after key diff starts and stops the per-agent tracking.
    _agent_details_by_id: dict[str, AgentDetails]
    # The observed agents the observe stream has reported alive at least once since this server started
    # (``listed_lifecycle_state``).
    _seen_alive_agent_ids: set[str]
    _agents: dict[str, AgentStateItem]
    # Agents this server created that the observe stream has not reported yet, with the number of
    # its full snapshots that have omitted each. A rebuild keeps them (observe reports a new agent
    # seconds after its create returns) until the stream reports one or omits it from enough
    # snapshots to say it never existed.
    _created_unobserved_by_id: dict[str, _CreatedAgentAwaitingObserve]
    # The session sweep's lifecycle: ``_session_sweep_stop`` ends the loop.
    _session_sweep_stop: threading.Event
    _session_sweep_thread: threading.Thread | None
    # agent id -> its discovered location (host/provider), maintained from the
    # observe snapshot/discovered/destroy events so messaging can resolve an
    # agent's location without a fresh find_all_agents discovery. Best-effort:
    # paths that mutate _agents without a discovery event (creation/refresh) skip
    # it, and a miss in get_agent_matches_by_id just falls back to discovery.
    _match_by_agent_id: dict[str, AgentMatch]
    # The chats minted here whose first agent mngr does not know yet, by chat id.
    _provisional_chats: dict[ChatId, ProvisionalChat]
    # The chats whose pending seed a send is carrying right now (``carry_pending_seed``): the
    # delivery runs outside the lock, and a second send overlapping it must go as typed rather
    # than carry the conversation again.
    _seed_carries_in_flight: set[ChatId]
    # A name shown for a chat before its rename lands: the automatic name, from the moment the
    # model answers until ``mngr rename`` (seconds of CLI startup) has carried it.
    _title_override_by_chat: dict[ChatId, str]
    # Renames made here that the observe stream has not reported yet, by agent id.
    _recent_rename_by_agent_id: dict[str, _RecentRename]
    # The chats whose rename by a person or an agent is running, counted, so no automatic name is shown or made
    # for them meanwhile.
    _chosen_renames_running_by_chat: dict[ChatId, int]
    # One lock per chat, held while a rename of it runs: two renames of one chat run one after the other.
    _rename_lock_by_chat: dict[ChatId, threading.Lock]
    # The chats a room's mention sent to and has not heard back from (the multiplayer spec, section 7.4), in
    # memory: a restart forgets them, and the room's working dot with them, which is harmless.
    _awaiting_by_chat: dict[ChatId, tuple[_AwaitedChat, ...]]
    # The records of the chats that have run on more than one agent, read from the store at
    # build (and on ``refresh_chat_records``); a chat with no record is its one agent.
    _chat_record_store: ChatRecordStore
    _chat_record_by_id: dict[ChatId, ChatRecord]
    # The recurring chats' pointer file (``recurring_chats.py``), read from the store once, at build; or the error
    # of that read, which leaves the file unwritten for good and every call of ``new_recurrence`` refused.
    _recurring_chats_store: RecurringChatsStore
    _recurring_chats: RecurringChatsFile | RecurringChatsError
    # Lists mngr's agents afresh, outside the lock: the first read of the agent list, and what confirms that a key's
    # chat is gone.
    _agent_lister: Callable[[], Sequence[AgentInfo]]
    # How many ended recurrences pruning keeps of each recurring chat; None keeps every one.
    _kept_recurrences: int | None
    # How long a call of ``new_recurrence`` waits for its agent's transcript to show the opening message taken.
    _opening_acceptance_seconds: float
    # The calls of ``new_recurrence`` this process runs, by key: one at a time for each key.
    _recurrence_calls_by_key: dict[RecurringChatKey, _RunningRecurrenceCall]
    # The settles of calls left in flight now running, by key: a settle holds its key, so a repeat of the call it
    # settles waits for it and any other call is refused.
    _recurrence_settles_by_key: dict[RecurringChatKey, _RecurrenceSettle]
    # The workspace-wide chat settings (the fast mode a new chat starts in), read on every create.
    _chat_settings: ChatSettingsStore
    # Where a chat's handoff files live (its summaries and prompts), beside its record.
    _chat_files_root: Path
    # Each chat's next-step suggestions: the set stored in its folder, and the sets remembered for it.
    _suggestions: ChatSuggestionStore
    _prompt_template_path: Path
    # The handoff runner's tie to the app state, set at composition (``set_handoff_capabilities``);
    # None (tests that never hand off) refuses every handoff.
    _handoff_capabilities: HandoffCapabilities | None
    # The ids of a chat's pending secret requests, which the app state's store holds; set at composition
    # (``set_pending_secret_request_ids_reader``). None (tests) = no chat has any.
    _pending_secret_request_ids_reader: Callable[[ChatId], tuple[str, ...]] | None
    _own_agent_id: str
    _own_work_dir: str
    _shutdown_event: ShutdownEvent
    # The reader of the observer's event file, once ``start`` has attached it.
    _follower: ObserveEventFollower | None
    # Whether a lifecycle event has ever been folded. A follower that started cleanly
    # is not yet proof of anything: it drops every line until a full-state snapshot
    # arrives, so the stream reads healthy only once one has.
    _has_received_lifecycle_event: bool
    # A second chat instance beside the live one (a preview), which leaves the work that acts
    # on the workspace's agents on its own initiative to the live chat.
    _is_secondary: bool
    _creation_cg: ConcurrencyGroup
    # Settled once a chat's creation thread has settled its record, whichever way; what
    # ``wait_for_chat_creation`` waits on. Dropped once waited on, with the record, or with
    # the chat, so what is held is bounded by the chats the workspace has rather than by
    # every chat it has ever created (nothing waits on most of them).
    _creation_settled_by_chat: dict[ChatId, _CreationSettlement]
    # The chats deleted while their create ran. They are listed nowhere, and the agent the create
    # makes is destroyed as it lands.
    _abandoned_creates: set[ChatId]
    # The provisional chats deleted lately, as they were when deleted, and when (monotonic seconds), for the
    # connect-time replay (``get_connect_replay``).
    _recent_discards: dict[ChatId, tuple[ProvisionalChat, float]]
    _mngr_binary: str
    _host_dir: Path
    _activity_tracked_agents: set[str]
    # Per-agent activity tracker, built from the agent's harness when tracking
    # starts. Owns that harness's cached transcript signals and its derivation;
    # see :mod:`harness_activity`.
    _activity_tracker_by_agent: dict[str, HarnessActivityTracker]
    _activity_state_by_agent: dict[str, ActivityState]
    # Per-agent live queued-message snapshot (a sibling of ``_activity_state_by_agent``),
    # pushed to the frontend on the agents WebSocket. Fed by the agent's watcher via
    # ``update_queued_messages`` and swept while IDLE through the per-agent idle handler
    # the watcher registers (its ``notify_idle`` -- the queue backstop), whose marks the
    # busy handler (``notify_busy``) undoes on IDLE->working.
    # All are dropped when activity tracking stops.
    _queued_messages_by_agent: dict[str, tuple[QueuedMessageState, ...]]
    _queue_idle_handler_by_agent: dict[str, Callable[[], list[dict[str, Any]]]]
    _queue_busy_handler_by_agent: dict[str, Callable[[], list[dict[str, Any]] | None]]
    # Per agent, whether a transcript event is the agent's own conversation's rather than a subagent's (the watcher's
    # ``is_main_session_event``): the activity tracker folds only those. Kept while activity tracking stops and
    # restarts, since the watcher that registered it outlives that and registers once; dropped with the watcher.
    _main_session_filter_by_agent: dict[str, Callable[[dict[str, Any]], bool]]
    # Per-agent live harness session (``HarnessSpec.session_class``): the control surface that
    # owns the send + its Sending records, tap availability, the native tap/interrupt dispatch,
    # daemon liveness (codex's app-server connection + ledger live inside its session), and the
    # per-agent model option set. Built when activity tracking starts (or on first endpoint
    # touch) and closed when tracking stops. Neither the manager nor the server names a harness
    # around it -- per-harness behavior is the session implementation's.
    _session_by_agent: dict[str, AgentHarnessSession]
    # The alt-harness sign-in preflight (injectable so tests skip the real CLI).
    # The last computed model choice per agent. The live read is harness-neutral (the
    # shared reader + the harness's registered state-file path), so there is no per-agent
    # resolver to cache -- the switch endpoint builds one inline. None = the harness has
    # recorded no model yet -> the bar renders no slots.
    _model_choice_by_agent: dict[str, ModelChoice | None]
    # The ONE model-state poller for every tracked agent: re-derives an agent's choice
    # whenever its ``model_state.json`` stamp changes (see :mod:`imbue.chat.harnesses.agent_file_poll`).
    _model_state_poller: AgentFilePoller
    # Per agent, the usage readings observed from its ``usage_state.json`` (see :mod:`imbue.chat.usage_state`);
    # with its ledger below, what its usage is derived from.
    _usage_file_by_agent: dict[str, UsageStateFile]
    # Per agent, how its account is paid for (read once from the account's credential; None: not known).
    _billing_by_agent: dict[str, BillingKind | None]
    # Per agent, the account its billing kind was read for, so a switch of account re-reads it.
    _billing_account_by_agent: dict[str, str | None]
    # Per agent, the account a switch relabeled it to and when (epoch seconds), so the account's span starts at the
    # switch itself rather than whenever the move is first noticed (``_cost_history_on_account``).
    _account_switch_by_agent: dict[str, AccountSwitchNote]
    # Per agent, every account it ran on, oldest first, with where each one's costs started (see CostBaseline).
    _cost_history_by_agent: dict[str, tuple[CostBaseline, ...]]
    # Per agent, its harness session's running cost counted by its rises (see SessionCostCounter), which the
    # baselines above are taken from; saved with them.
    _session_cost_by_agent: dict[str, SessionCostCounter]
    # Per account (``_usage_account_key_locked``): its plan limits as whichever of its agents learned them last.
    _account_limits_by_key: dict[str, AccountLimits]
    # Per agent, the usage last derived (None: no file and no reply).
    _usage_by_agent: dict[str, AgentUsage | None]
    # Per live agent: one record per reply of its transcript, folded as its events arrive, which the chat's
    # running usage totals (``_refresh_usage_totals``) and its usage card's figures (``_apply_usage_locked``) read.
    _usage_ledger_by_agent: dict[str, SegmentLedger]
    # A finished agent's share of its chat's usage, counted once from its transcript, by (agent id, end time).
    _finished_segment_usage: dict[tuple[str, str | None], SegmentUsage]
    # The finished agents' shares still to be counted, by the same key, oldest first: read one at a time on a thread
    # of their own (``_read_finished_usages``), never on the usage poller's, whose pass would stall on a long
    # transcript; and whether that thread is running.
    _finished_usage_reads: dict[tuple[str, str | None], _FinishedUsageRead]
    _is_finished_usage_reader_running: bool
    # Bumped by each re-pricing (``reprice_usage``) and each change of the accounts index, so a finished agent's usage
    # counted at the old prices, or with the old account names and billing, while either landed is not cached.
    _finished_usage_generation: int
    # The list prices a reply no harness priced is estimated at (None: none, so no reply is estimated).
    _model_prices: ModelPriceTable | None
    # Whether usage totals moved since the last push: the usage poller's next pass pushes them, once.
    _is_usage_broadcast_pending: bool
    # The live agents whose replies moved since the usage poller's last pass: its next pass recounts their chats'
    # running totals, once each, off the thread that delivered the replies (``_flush_usage_broadcast``).
    _usage_totals_stale_agents: set[str]
    # Reads a live agent's helper's events so far; and per live agent, the helpers already read that way.
    _live_helper_reader: Callable[[AgentInfo, str], list[dict[str, Any]]] | None
    _seeded_helpers_by_agent: dict[str, set[str]]
    # Per (account id, harness): the account's name as the usage panel shows it and how it is paid for, read once
    # and forgotten when the accounts index changes.
    _account_view_by_key: dict[tuple[str, HarnessType], _AccountView]
    # Reads a finished agent's transcript for its usage: (main events, each helper's events). Set by the app state.
    _segment_events_loader: (
        Callable[[ChatSegmentInfo], tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]] | None
    )
    # The same poller over every tracked agent's ``usage_state.json``: folds each new reading in.
    _usage_state_poller: AgentFilePoller
    # The same poller over every tracked agent's ``compacting`` marker (for the harnesses whose
    # tracker declares one): re-derives the agent's activity when the marker appears or goes.
    _compacting_marker_poller: AgentFilePoller
    # The same poller over the ``active`` marker of every tracked agent whose tracker asks for it
    # (``is_active_marker_polled``): re-derives the agent's activity when a turn starts or ends
    # with nothing else to say so.
    _active_marker_poller: AgentFilePoller
    # Per agent, the compaction this chat asked for and has not seen finish: when it asked
    # (monotonic) and why. Counts as COMPACTING for at most ``PENDING_COMPACTION_TIMEOUT_SECONDS``.
    _compaction_pending_by_agent: dict[str, tuple[float, CompactionCause]]
    # Per agent, the cause of the compaction last seen in progress, kept until its compacted
    # event arrives (which is stamped with it), its request expires, or the next compaction
    # replaces it; a compacted event uses it only while it was shown recently (see below).
    _compaction_cause_by_agent: dict[str, CompactionCause]
    # Per agent, when (monotonic) the remembered cause above was last shown. A cause not shown for
    # ``PENDING_COMPACTION_TIMEOUT_SECONDS`` belongs to a compaction that ended unseen (one an
    # interrupt cancelled), so it does not label a later one.
    _compaction_cause_seen_at_by_agent: dict[str, float]
    # Per agent, the recorded time of the stale ``compacting`` marker already logged, so a
    # stale marker is logged once rather than on every recompute.
    _logged_stale_compacting_marker_by_agent: dict[str, float]
    # The candidates of the idle sweep in flight, with when it started (monotonic). The plugin call
    # reports what it compacted only once every send returns, so until then a compaction of one of
    # these agents is taken to be the sweep's.
    _sweep_started_at_by_agent: dict[str, float]
    # Per agent, when (monotonic) its latest compacted event was stamped, so a sweep request reported
    # after its compaction already finished is not shown as a compaction still running.
    _compaction_finished_at_by_agent: dict[str, float]
    # The poller over each chat's background-task marker directory (watched beside its active agent):
    # re-reads a chat's tasks whenever its directory's entries change, and after every pass rechecks
    # the pids of every chat with markers, since a marker going stale touches no file.
    _background_tasks_poller: AgentFilePoller
    # The poller over the account index, whichever process writes it: every page is told the account list changed, so
    # a chat whose account was removed elsewhere shows it at once rather than on its next send.
    _accounts_index_poller: AgentFilePoller
    # Reads each chat's background-task markers; None (tests that need none) reads no tasks.
    _background_tasks: BackgroundTaskReader | None
    # Per chat, its live background tasks as the poller last read them; a chat with none has no
    # entry. A non-empty entry makes the chat busy.
    _background_tasks_by_chat: dict[ChatId, tuple[BackgroundTask, ...]]
    # Held across one marker read and the store of what it read, so a slow read cannot overwrite
    # a newer one; separate from ``_lock`` so the file reads never hold up the rest of the manager.
    _background_tasks_read_lock: threading.Lock
    # Per agent, the finished harness tasks whose markers wait for the turn their notice starts, so
    # the chat goes from background to working in one update rather than reading idle in between.
    _finished_tasks_awaiting_turn_by_agent: dict[str, _FinishedTasksAwaitingTurn]
    # The chats whose agent the observe stream last reported in a running lifecycle state.
    _running_chat_ids: frozenset[ChatId]
    # When each chat was last messaged from the UI, kept on disk so a restart seeds the OOM
    # prioritizer's recency ranking from real history.
    _message_stamps: MessageStampStore
    # When each chat's agent last finished a turn, kept on disk; with the message stamps, when the chat was last
    # active, which the chat list orders on and shows.
    _reply_stamps: MessageStampStore
    # Which chat is the workspace's main chat (``main_chat.py``), kept on disk so a restart keeps it.
    _main_chat: MainChatStore
    # Whether the main chat's agent is started again whenever it is found stopped (the live chat app's).
    _keeps_main_chat_awake: bool
    # When this manager last started each main-chat agent it found stopped, monotonic seconds.
    _main_chat_wake_started_at: dict[str, float]
    # Re-tags chat agents' OOM ``oom_score_adj`` from live activity: page presence and
    # messages (via ``record_presence`` and ``record_message_sent``, from the chat app's
    # presence and send routes),
    # lifecycle changes (via ``record_running_chats``, from the observe stream),
    # and elapsed idle time (via its own slow sweep, started in ``start``). A chat
    # is protected while engaged and climbs past the worker band once it has been
    # left alone long enough.
    _oom_prioritizer: ChatOomPrioritizer
    # Every chat page's presence reports: what the OOM prioritizer reads open and visible from, and
    # who is watching a chat (a page shown and focused), which the notify path asks.
    _presence: PresenceTracker
    # Tells the Imbue Studio app a chat was read when it goes from unwatched to watched. Reaches the
    # app only when ``build`` was given the gateway; the default drops every call.
    _imbue_studio_notifications: ImbueStudioNotificationsClient
    # The chats whose current sign-in failure the app's feed was already told of.
    _sign_in_failure_notices: SignInFailureNotices
    # Runs periodic idle compaction (mngr's autocompact plugin, in process) for the opted-in chats.
    _autocompactor: ChatAutoCompactor
    # The usage-limit retries the user armed, each run once its limit resets (``limit_retry.py``).
    _limit_retries: LimitRetryScheduler
    # Surfaces the window of a chat created from outside with an auto-open label (the Imbue
    # Studio app's update and help chats): fed the agents that appear and go, seeded once with the
    # agents found at startup. Delivers through the shell, so ``main`` installs one that can
    # reach it; the default reaches nobody, so a manager a test builds opens no windows.
    _auto_open: AutoOpenReactor
    # Whether the agent list has been read from mngr at least once (the initial discovery
    # or the observe stream's first full snapshot). Before that the list is empty because
    # nothing has been asked yet, not because there are no agents, and the routes answer
    # "not ready" rather than an empty list.
    _is_agent_list_known: bool
    # Whether the initial discovery raised, leaving only the observer's first snapshot to read the list.
    _has_initial_discovery_failed: bool
    # Per agent, the ids of the filed permission requests no verdict has landed for, folded
    # from the transcript events the watcher parses. A non-empty set is the chat's
    # ``attention`` status.
    _pending_permission_ids_by_agent: dict[str, set[str]]
    # Whether this process has set the ``permission_request_filed`` onboarding marker, so a transcript read
    # again (a watcher's backlog) does not write it again.
    _is_permission_request_marker_set: bool
    # Per agent, the send-time ids of its in-flight sends that are waiting for it to come up. A
    # non-empty set, less the withdrawn ones, is the snapshot's ``is_connecting``; the whole set
    # keeps the chat reading as revived while a send's start is still running.
    _connecting_message_ids_by_agent: dict[str, set[str]]
    # The connecting sends that started their stopped agent, by send-time id, until their send ends:
    # the snapshot's ``is_waking_up``.
    _waking_message_ids: set[str]
    # Per agent, the connecting sends that have not been handed to it yet, by send-time id, in
    # the order they were sent: the ones Stop can still take back.
    _withdrawable_sends_by_agent: dict[str, dict[str, str]]
    # The send-time ids Stop took back while they waited for their agent, until their send ends.
    _withdrawn_message_ids: set[str]
    # The agents a sign-in is restarting, until the message their sign-in failure refused, if any, is
    # sent again or given up on: the snapshot's ``is_resending_after_sign_in``. Counted per agent, since
    # two sign-ins of one account can overlap and the agent is resending until the later one settles.
    _pending_resends_after_sign_in_by_agent: dict[str, int]
    # Held for the whole of one of the agent's resends (after a sign-in, or of messages lost with its process), so
    # another resend of it (a second, overlapping sign-in's) reads the transcript only once the first one's
    # message has landed, and does not send it again.
    _resend_locks_by_agent: dict[str, threading.Lock]
    # The messages delivered to each agent of a harness that can lose one with its process, kept until the
    # process exits (when the ones its transcript does not hold are sent again) or they grow old.
    _unrecorded_sends_by_agent: dict[str, list[_UnrecordedSend]]
    # The (agent, text) pairs being sent again after a process exit, so their delivery is kept as a resend.
    _lost_sends_being_resent: set[tuple[str, str]]
    # How many stops of each agent's turn or process are under way (``letting_go_of_unrecorded_sends``).
    _letting_go_counts_by_agent: dict[str, int]
    # How many such stops have begun for each agent, so a send in flight can tell that one began after it did.
    _stops_begun_by_agent: dict[str, int]
    # The agents whose process died mid-turn (``is_turn_cut_off``), kept until a message is delivered to them, a turn
    # runs again, or their process is restarted on purpose: the main chat's automatic wake revives the process
    # without the turn, and the chat must still say it was cut off.
    _interrupted_agent_ids: set[str]
    # Retired chat members found running whose stop is under way, so a burst of observe events starts one stop each.
    _retired_stops_in_flight: set[str]
    # How many restarts of each chat's agent on request are under way (``restarting_on_request``); never written to disk.
    _restarts_on_request_by_chat: dict[ChatId, int]
    _resent_sends_by_chat: dict[ChatId, tuple[ResentSendSnapshot, ...]]
    # Broadcasts committed codex user-turns emitted by a ledger to the agent's transcript stream
    # (the same SSE fan-out the session watcher's events use). The ledger owns live user-turns and
    # the file reader suppresses them, so this is how a ledger-owned user-turn reaches the
    # UI. Keyed by agent id: the app state streams to the chat whose transcript holds the agent. Set
    # once at composition (``set_transcript_broadcaster``) because the manager is built before the
    # event-queue fan-out exists; ``None`` (tests) makes ledger user-turns a no-op.
    _transcript_broadcaster: Callable[[str, list[dict[str, Any]]], None] | None
    # Runs a switch's append of its successor to the record and streams the chat's transcript from the switch on (the
    # app state holds the streams and the read). Set once at composition (``set_switch_publisher``); ``None`` (tests)
    # = the append alone.
    _switch_publisher: Callable[[ChatId, int, Callable[[], object]], None] | None
    # Hears every chat-list push beside the pages: the tray's feed to the shell. Set once at composition
    # (``set_chats_updated_listener``); ``None`` (tests, a secondary) = nobody beside the pages.
    _chats_updated_listener: Callable[[list[ChatSnapshot]], object] | None
    # What hears that a turn ended in a chat (``set_turn_end_listener``); ``None`` (tests, a secondary) = nobody.
    _turn_end_listener: Callable[[ChatId], object] | None
    # A chat's author annotations, which live on the app state the manager must not import: they say who has written
    # in the chat (the multiplayer spec, section 5.4) and who sent each message not on its transcript yet. Set once
    # at composition (``set_author_annotations_reader``); ``None`` (tests) = no chat has any.
    _author_annotations_reader: Callable[[ChatId], tuple[AuthorAnnotation, ...]] | None
    # Evicts one agent's session watcher (releasing its resident transcript, thread, and
    # filesystem watches). Set once at composition (``set_watcher_eviction_callback``) --
    # the watcher registry lives on the app state, which the manager must not import; the
    # manager only knows WHEN an agent is positively gone or an archived member stopped.
    # ``None`` (tests) = no eviction.
    _watcher_eviction_callback: Callable[[str], None] | None
    # Drops what stopped chats nobody is streaming hold resident, after every observe event.
    # Set once at composition (``set_unviewed_transcript_release``); the app state knows who
    # is streaming. ``None`` (tests) = no release.
    _unviewed_transcript_release: Callable[[], None] | None
    # Whether a session watcher reads the agent's transcript (so a compacted event can end its
    # compaction). Set once at composition (``set_session_watcher_check``); the app state holds
    # the watchers. ``None`` (tests) = no agent is watched.
    _session_watcher_check: Callable[[str], bool] | None
    # Ends every open stream of a chat by its id. Set once at composition
    # (``set_chat_stream_ender``); the streams live on the app state. ``None`` (tests) = none ended.
    _chat_stream_ender: Callable[[str], None] | None

    @classmethod
    def build(
        cls,
        broadcaster: WebSocketBroadcaster,
        messenger: MngrMessenger = _DEFAULT_MESSENGER,
        mngr_binary: str = _DEFAULT_MNGR_BINARY,
        message_stamps: MessageStampStore | None = None,
        reply_stamps: MessageStampStore | None = None,
        main_chat: MainChatStore | None = None,
        keeps_main_chat_awake: bool = False,
        auto_open: AutoOpenReactor | None = None,
        chat_record_store: ChatRecordStore | None = None,
        chat_files_root: Path = DEFAULT_CHAT_RECORDS_ROOT,
        prompt_template_path: Path = DEFAULT_PROMPT_TEMPLATE_PATH,
        chat_settings: ChatSettingsStore | None = None,
        autocompactor: ChatAutoCompactor | None = None,
        is_secondary: bool = False,
        imbue_studio_gateway: GatewayAccess | None = None,
        background_tasks: BackgroundTaskReader | None = None,
        recurring_chats_store: RecurringChatsStore | None = None,
        agent_lister: Callable[[], Sequence[AgentInfo]] = discover_agents,
        kept_recurrences: int | None = KEPT_RECURRENCES,
        opening_acceptance_seconds: float = OPENING_ACCEPTANCE_SECONDS,
        model_prices: ModelPriceTable | None = None,
    ) -> Self:
        """Build an AgentManager with the given broadcaster.

        ``messenger`` is the agent-messaging collaborator; it defaults to the
        real mngr discover/send. Tests pass one whose ``discover``/``send`` are
        fakes to avoid touching mngr. ``mngr_binary`` is the path or name of the
        mngr executable used for the agent-creation, rename, stop, and destroy
        commands. ``message_stamps`` remembers when each chat was
        last messaged; the default keeps that in memory only, so a real server
        passes one backed by the chat app's data directory, as it does ``main_chat``, which
        holds the workspace's main chat (``main_chat.py``). ``keeps_main_chat_awake`` starts the main chat's agent
        again whenever it is found stopped; the live chat app sets it, and a test that does not ask for it never
        runs ``mngr start``. ``auto_open``
        surfaces labeled chats' windows; the default remembers nothing and reaches
        no shell, so a real server passes one backed by the ledger and the shell.
        ``chat_record_store`` holds the records of the chats that have run on several
        agents; the default holds them in memory only, so a real server passes one backed
        by the chat app's data directory. ``chat_files_root`` is where a handoff's summaries
        and prompts go (beside the records), and ``prompt_template_path`` the reference
        document the successor's first message is filled in from. ``chat_settings`` holds the
        workspace's fast-mode turn limit; the default keeps it in memory only.
        ``is_secondary`` marks a second chat instance beside the live one (a preview): it
        withholds the chat memory scores, the automatic context compaction, the
        resumption of unfinished switches, the stop of a retired member found running, and the
        run of armed usage-limit retries, all of which belong to the live chat alone, and
        refuses every switch (a handoff or a rebind) and every usage-limit retry, since its chat
        records are a scratch copy.
        ``imbue_studio_gateway`` is how the Imbue Studio app is reached to mark a chat read when the user
        starts watching it; the default reaches nobody. ``background_tasks`` reads each chat's
        background-task markers; the default reads none, so no chat is ever busy on a task.
        ``recurring_chats_store`` holds the recurring chats' pointer file; the default holds it in memory only,
        so a real server passes one backed by the chat app's data directory. A file this build cannot read
        refuses every call of ``new_recurrence`` and is never written; ordinary chats are unaffected.
        ``agent_lister`` lists mngr's agents afresh, to confirm that a recurring chat the manager no longer tracks is
        gone; a test passes one that lists what it says.
        ``kept_recurrences`` is how many ended recurrences pruning keeps of each recurring chat; the default keeps
        every one, and a test gives a finite one. ``opening_acceptance_seconds`` is how long a call of
        ``new_recurrence`` waits for its agent to take the opening message; a test gives a short one.
        ``model_prices`` is the list-price table a reply its harness does not price is estimated at; the default has
        none, so no reply is estimated.
        """
        manager = cls.__new__(cls)
        manager._broadcaster = broadcaster
        manager._messenger = messenger
        manager._lock = threading.Lock()
        manager._records_changed = threading.Condition(manager._lock)
        manager._autocompact_toggle_lock = threading.Lock()
        manager._session_sweep_stop = threading.Event()
        manager._session_sweep_thread = None
        manager._agent_details_by_id = {}
        manager._seen_alive_agent_ids = set()
        manager._agents = {}
        manager._created_unobserved_by_id = {}
        manager._match_by_agent_id = {}
        manager._chat_record_store = chat_record_store if chat_record_store is not None else InMemoryChatRecordStore()
        manager._chat_record_by_id = manager._chat_record_store.read_all()
        manager._provisional_chats = seeded_provisional_chats(manager._chat_record_by_id)
        manager._recurring_chats_store = (
            recurring_chats_store if recurring_chats_store is not None else InMemoryRecurringChatsStore()
        )
        try:
            manager._recurring_chats = manager._recurring_chats_store.read()
        except RecurringChatsError as e:
            _loguru_logger.error("Recurring chats are unavailable until the chat app restarts: {}", e)
            manager._recurring_chats = e
        manager._kept_recurrences = kept_recurrences
        manager._opening_acceptance_seconds = opening_acceptance_seconds
        manager._recurrence_calls_by_key = {}
        manager._recurrence_settles_by_key = {}
        manager._agent_lister = agent_lister
        manager._seed_carries_in_flight = set()
        manager._title_override_by_chat = {}
        manager._recent_rename_by_agent_id = {}
        manager._chosen_renames_running_by_chat = {}
        manager._rename_lock_by_chat = {}
        manager._awaiting_by_chat = {}
        manager._chat_settings = chat_settings if chat_settings is not None else ChatSettingsStore(path=None)
        manager._chat_files_root = chat_files_root
        manager._suggestions = ChatSuggestionStore(chat_files_root=chat_files_root)
        manager._prompt_template_path = prompt_template_path
        manager._handoff_capabilities = None
        manager._pending_secret_request_ids_reader = None
        manager._own_agent_id = os.environ.get("MNGR_AGENT_ID", "")
        manager._own_work_dir = os.environ.get("MNGR_AGENT_WORK_DIR", "")
        manager._shutdown_event = ShutdownEvent.build_root()
        manager._follower = None
        manager._has_received_lifecycle_event = False
        manager._is_secondary = is_secondary
        manager._creation_cg = ConcurrencyGroup(name="agent-creation")
        manager._creation_cg.__enter__()
        manager._creation_settled_by_chat = {}
        manager._mngr_binary = mngr_binary
        manager._host_dir = get_host_dir()
        manager._activity_tracked_agents = set()
        manager._activity_tracker_by_agent = {}
        manager._activity_state_by_agent = {}
        manager._queued_messages_by_agent = {}
        manager._queue_idle_handler_by_agent = {}
        manager._queue_busy_handler_by_agent = {}
        manager._main_session_filter_by_agent = {}
        manager._session_by_agent = {}
        manager._model_choice_by_agent = {}
        manager._usage_file_by_agent = {}
        manager._billing_by_agent = {}
        manager._billing_account_by_agent = {}
        manager._account_switch_by_agent = {}
        manager._cost_history_by_agent = {}
        manager._session_cost_by_agent = {}
        manager._account_limits_by_key = {}
        manager._usage_by_agent = {}
        manager._usage_ledger_by_agent = {}
        manager._finished_segment_usage = {}
        manager._finished_usage_reads = {}
        manager._is_finished_usage_reader_running = False
        manager._finished_usage_generation = 0
        manager._model_prices = model_prices
        manager._segment_events_loader = None
        manager._account_view_by_key = {}
        manager._is_usage_broadcast_pending = False
        manager._usage_totals_stale_agents = set()
        manager._live_helper_reader = None
        manager._seeded_helpers_by_agent = {}
        manager._background_tasks = background_tasks
        manager._background_tasks_by_chat = {}
        manager._background_tasks_read_lock = threading.Lock()
        manager._finished_tasks_awaiting_turn_by_agent = {}
        manager._running_chat_ids = frozenset()
        manager._background_tasks_poller = AgentFilePoller.build(
            list_paths=manager._list_background_task_dirs,
            on_file_changed=manager._on_background_tasks_dir_changed,
            thread_name="background-tasks-poll",
            on_pass_complete=manager._recheck_busy_chats,
        )
        manager._accounts_index_poller = AgentFilePoller.build(
            list_paths=lambda: {"accounts": index_path()},
            on_file_changed=manager._on_accounts_index_changed,
            thread_name="accounts-index-poll",
        )
        manager._model_state_poller = AgentFilePoller.build(
            list_paths=manager._list_model_state_paths,
            on_file_changed=manager._on_model_state_changed,
            thread_name="model-state-poll",
        )
        manager._usage_state_poller = AgentFilePoller.build(
            list_paths=manager._list_usage_state_paths,
            on_file_changed=manager._on_usage_state_changed,
            thread_name="usage-state-poll",
            on_pass_complete=manager._flush_usage_broadcast,
        )
        manager._compacting_marker_poller = AgentFilePoller.build(
            list_paths=manager._list_compacting_marker_paths,
            on_file_changed=manager._on_activity_marker_changed,
            thread_name="compacting-marker-poll",
        )
        manager._active_marker_poller = AgentFilePoller.build(
            list_paths=manager._list_polled_active_marker_paths,
            on_file_changed=manager._on_activity_marker_changed,
            thread_name="active-marker-poll",
        )
        manager._compaction_pending_by_agent = {}
        manager._compaction_cause_by_agent = {}
        manager._compaction_cause_seen_at_by_agent = {}
        manager._logged_stale_compacting_marker_by_agent = {}
        manager._sweep_started_at_by_agent = {}
        manager._compaction_finished_at_by_agent = {}
        manager._message_stamps = message_stamps if message_stamps is not None else MessageStampStore(path=None)
        manager._reply_stamps = reply_stamps if reply_stamps is not None else MessageStampStore(path=None)
        manager._main_chat = main_chat if main_chat is not None else MainChatStore(path=None)
        manager._keeps_main_chat_awake = keeps_main_chat_awake
        manager._main_chat_wake_started_at = {}
        manager._transcript_broadcaster = None
        manager._switch_publisher = None
        manager._chats_updated_listener = None
        manager._turn_end_listener = None
        manager._author_annotations_reader = None
        manager._watcher_eviction_callback = None
        manager._unviewed_transcript_release = None
        manager._session_watcher_check = None
        manager._chat_stream_ender = None
        manager._auto_open = (
            auto_open
            if auto_open is not None
            else AutoOpenReactor(ledger=AutoOpenLedger(path=None), shell=DisconnectedShell())
        )
        # A restored seeded chat is still owed its window when no client saw it before this app
        # restarted; the ledger tells the reactor which, so a delivered one stays as it was.
        for restored_chat_id in manager._provisional_chats:
            manager._auto_open.request_open(restored_chat_id)
        manager._is_agent_list_known = False
        manager._has_initial_discovery_failed = False
        manager._pending_permission_ids_by_agent = {}
        manager._is_permission_request_marker_set = False
        manager._connecting_message_ids_by_agent = {}
        manager._waking_message_ids = set()
        manager._withdrawable_sends_by_agent = {}
        manager._abandoned_creates = set()
        manager._recent_discards = {}
        manager._withdrawn_message_ids = set()
        manager._pending_resends_after_sign_in_by_agent = {}
        manager._resend_locks_by_agent = {}
        manager._unrecorded_sends_by_agent = {}
        manager._lost_sends_being_resent = set()
        manager._letting_go_counts_by_agent = {}
        manager._restarts_on_request_by_chat = {}
        manager._stops_begun_by_agent = {}
        manager._interrupted_agent_ids = set()
        manager._retired_stops_in_flight = set()
        manager._resent_sends_by_chat = {}
        manager._presence = PresenceTracker()
        manager._imbue_studio_notifications = ImbueStudioNotificationsClient(
            gateway=imbue_studio_gateway, resolve_agent_id=manager.current_agent_id_of_chat
        )
        manager._sign_in_failure_notices = SignInFailureNotices()
        # Built last: its ``list_chat_ids`` / ``resolve_process_started_at`` callbacks
        # read ``_agents`` / ``_lock`` / ``_host_dir``, which are set above.
        manager._oom_prioritizer = ChatOomPrioritizer(
            list_chat_ids=manager.get_chat_ids,
            resolve_pids_by_chat_id=manager._resolve_active_pids_by_chat_id,
            # A secondary's presence is its own windows', not the workspace's, and the scores it
            # would write are the live chat's, so it keeps an inert prioritizer.
            set_adj=None if is_secondary else set_oom_score_adj,
            resolve_process_started_at=manager._read_active_process_started_at,
            presence=manager._presence,
            list_idle_recurring_chat_ids=manager.list_idle_recurring_chat_ids,
        )
        manager._limit_retries = LimitRetryScheduler.build(
            chat_files_root=chat_files_root,
            run_retry=manager._run_limit_retry,
            on_disarmed=lambda _chat_id: manager._broadcast_chats_updated(),
        )
        manager._autocompactor = (
            autocompactor
            if autocompactor is not None
            else ChatAutoCompactor.build(
                list_opted_in_chat_agent_names=manager.get_opted_in_running_chat_agent_names,
                compact=lambda names: compact_stale_opted_in_agents(
                    names, manager.get_provider_names_of_agents(names)
                ),
                on_compaction_requested=manager.note_sweep_compaction_requested,
                on_sweep_started=manager.note_sweep_started,
                on_sweep_finished=manager.note_sweep_finished,
                harness_of_agent=manager.get_harness_of_agent_named,
            )
        )
        return manager

    def _resolve_active_pids_by_chat_id(self, chat_ids: Sequence[ChatId]) -> dict[ChatId, list[int]]:
        """The pids of the processes each chat runs on, for the OOM prioritizer, from one read of the pid registry.

        A chat with no active agent, or whose agent has no live process, maps to an empty list.
        """
        pids_by_agent_id = live_pids_by_agent_id()
        pids_by_chat_id: dict[ChatId, list[int]] = {}
        for chat_id in chat_ids:
            active_agent_id = self._active_agent_id_of_chat(chat_id)
            pids_by_chat_id[chat_id] = (
                [] if active_agent_id is None else sorted(pids_by_agent_id.get(active_agent_id, []))
            )
        return pids_by_chat_id

    def _read_active_process_started_at(self, chat_id: ChatId) -> float | None:
        """When the process a chat runs on started, for the OOM prioritizer; None for a chat with no active agent."""
        active_agent_id = self._active_agent_id_of_chat(chat_id)
        return None if active_agent_id is None else self._read_agent_process_started_at(active_agent_id)

    def _active_agent_id_of_chat(self, chat_id: ChatId) -> str | None:
        """The agent a chat runs on, from its record, else the chat's own id under the own-chat rule.

        Lock-free (a single ``dict.get``, atomic under the GIL): the OOM prioritizer calls this
        from a thread that may already hold ``_lock``, which is not reentrant. The chat ids it
        hands over come from ``get_chat_ids``, which never names an archived member, so the
        own-chat fallback is right for every id that reaches here.
        """
        record = self._chat_record_by_id.get(chat_id)
        if record is None:
            return str(chat_id)
        return _stand_in_active_agent_id(record)

    def start(self) -> None:
        """Perform initial agent discovery, then follow the observer's event stream.

        Also seeds and starts the OOM prioritizer and autocompactor. Seeding happens
        before the sweep so the first pass ranks chats against their real message history
        rather than treating a restart as "nothing has ever been messaged".
        """
        self._initial_discover()
        if self._background_tasks is not None:
            self._background_tasks.create_root()
        self._auto_open.start()
        self._seed_oom_prioritizer()
        self._oom_prioritizer.start()
        self._background_tasks_poller.start()
        self._accounts_index_poller.start()
        self._model_state_poller.start()
        self._usage_state_poller.start()
        self._compacting_marker_poller.start()
        self._active_marker_poller.start()
        if not self._is_secondary:
            self._autocompactor.start()
            self._limit_retries.start()
        self._start_session_sweep()
        self._start_follow()
        if not self._is_secondary:
            self._resume_handoffs()

    def start_without_observe(self) -> None:
        """Start with initial discovery only, following no event stream. For testing."""
        self._initial_discover()

    def stop(self) -> None:
        """Stop the follower, the session sweep, and creation threads."""
        self._shutdown_event.set()
        self._oom_prioritizer.stop()
        self._imbue_studio_notifications.shutdown()
        self._autocompactor.stop()
        self._limit_retries.stop()
        self._auto_open.stop()
        self._background_tasks_poller.stop()
        self._accounts_index_poller.stop()
        self._model_state_poller.stop()
        self._usage_state_poller.stop()
        self._compacting_marker_poller.stop()
        self._active_marker_poller.stop()

        self._session_sweep_stop.set()
        if self._session_sweep_thread is not None:
            self._session_sweep_thread.join(timeout=5)
            self._session_sweep_thread = None

        with self._lock:
            follower = self._follower
            self._follower = None
        if follower is not None:
            follower.stop()

        self._creation_cg.__exit__(None, None, None)

        with self._lock:
            sessions = list(self._session_by_agent.values())
            self._session_by_agent.clear()
            self._activity_tracked_agents.clear()
            self._activity_tracker_by_agent.clear()
            self._activity_state_by_agent.clear()
            self._queued_messages_by_agent.clear()
            self._queue_idle_handler_by_agent.clear()
            self._queue_busy_handler_by_agent.clear()
            self._main_session_filter_by_agent.clear()
            self._model_choice_by_agent.clear()
            self._usage_file_by_agent.clear()
            self._billing_by_agent.clear()
            self._billing_account_by_agent.clear()
            self._account_switch_by_agent.clear()
            self._cost_history_by_agent.clear()
            self._session_cost_by_agent.clear()
            self._account_limits_by_key.clear()
            self._usage_by_agent.clear()
            self._usage_ledger_by_agent.clear()
            self._usage_totals_stale_agents.clear()
            self._seeded_helpers_by_agent.clear()
            self._finished_segment_usage.clear()
            self._finished_usage_reads.clear()
            self._compaction_pending_by_agent.clear()
            self._compaction_cause_by_agent.clear()
            self._compaction_cause_seen_at_by_agent.clear()
            self._logged_stale_compacting_marker_by_agent.clear()
            self._sweep_started_at_by_agent.clear()
            self._compaction_finished_at_by_agent.clear()
        for session in sessions:
            session.close()

    @property
    def broadcaster(self) -> WebSocketBroadcaster:
        """The WebSocketBroadcaster this manager owns. Primarily useful to
        callers that need to reuse the same broadcaster across related
        application state (``ChatAppState.broadcaster`` reads it here, so a manager
        a test injects brings its broadcaster with it)."""
        return self._broadcaster

    @property
    def chat_files_root(self) -> Path:
        """The directory holding one folder per chat, which goes with the chat when it is destroyed."""
        return self._chat_files_root

    def is_agent_list_known(self) -> bool:
        """Whether the agent list has been read from mngr at least once."""
        with self._lock:
            return self._is_agent_list_known

    def is_agent_list_unreadable(self) -> bool:
        """Whether the agent list is unread with nothing on its way to read it: the initial discovery failed and the
        observer's stream is not being followed, so only the observer's return brings the list."""
        with self._lock:
            if self._is_agent_list_known or not self._has_initial_discovery_failed:
                return False
            follower = self._follower
        return follower is None or follower.failure_detail() is not None

    def note_agent_list_known(self) -> None:
        """Mark the agent list as read; the discovery paths call this, and a test that seeds ``_agents`` directly."""
        with self._lock:
            self._is_agent_list_known = True

    def _broadcast_chats_updated(self) -> None:
        """Push the chat list (``chats_updated_message``) to every WebSocket client (and the snapshots to the listener
        the composition root installed, which tells the shell's tray); and wake the main chat if the list now shows it
        stopped."""
        snapshots = self.get_chat_snapshots()
        self._broadcaster.broadcast_chats_updated(
            snapshots, self.get_main_chat_id(), self.get_first_conversation_state()
        )
        if self._chats_updated_listener is not None:
            self._chats_updated_listener(snapshots)
        self._wake_main_chat_if_stopped()

    def set_chats_updated_listener(self, listener: Callable[[list[ChatSnapshot]], object]) -> None:
        """Install what hears every chat-list push beside the pages: the tray's feed to the shell (the multiplayer
        spec, section 6.4). The composition root calls this once."""
        self._chats_updated_listener = listener

    def set_turn_end_listener(self, listener: Callable[[ChatId], object]) -> None:
        """Install what hears that a turn ended in a chat, once its harness has closed the turn: what works out the
        chat's next-step suggestions (``suggestion_generation.py``). It is called on the thread that saw the turn
        end, so it must hand its work off."""
        self._turn_end_listener = listener

    def set_author_annotations_reader(self, reader: Callable[[ChatId], tuple[AuthorAnnotation, ...]]) -> None:
        """Install what reads a chat's author annotations, for its snapshot: who has written in it (the multiplayer
        spec, section 5.4), and who sent each message it shows before the transcript does. The annotations live on
        the app state. The composition root calls this once."""
        self._author_annotations_reader = reader

    def _wake_main_chat_if_stopped(self) -> None:
        """Start the main chat's agent, on a thread of its own, when it is stopped: the main chat never sleeps.

        Whatever stopped it (a stop from a menu, a routine, the memory guard shedding it), the next chat-list push
        finds it dead and starts it again. A chat switching agents is left to its switch, and a start is not tried
        again for ``MAIN_CHAT_WAKE_RETRY_SECONDS``. Only a manager built with ``keeps_main_chat_awake`` does this.
        """
        if not self._keeps_main_chat_awake:
            return
        main_chat_id = self.get_main_chat_id()
        if main_chat_id is None:
            return
        with self._lock:
            chat = self._resolve_chat_locked(main_chat_id)
            agent = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
            if chat is None or agent is None or chat.transition is not None or not is_lifecycle_dead(agent.state):
                return
            now = time.monotonic()
            last_started_at = self._main_chat_wake_started_at.get(agent.id)
            if last_started_at is not None and now - last_started_at < MAIN_CHAT_WAKE_RETRY_SECONDS:
                return
            self._main_chat_wake_started_at[agent.id] = now
        self._creation_cg.start_new_thread(
            target=self._wake_agent,
            args=(agent.id, agent.name),
            name=f"wake-main-chat-{agent.id[-8:]}",
            is_checked=False,
        )

    def _wake_agent(self, agent_id: str, agent_name: str) -> None:
        """``mngr start`` a stopped agent, without a resume prompt, and reflect it as alive at once."""
        result = run_local_command_modern_version(
            command=[self._mngr_binary, "start", agent_name, "--no-resume"],
            cwd=None,
            is_checked=False,
            timeout=_MAIN_CHAT_WAKE_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            _loguru_logger.warning(
                "Could not wake the main chat's agent {}: {}", agent_name, result.stderr.strip()[:300]
            )
            return
        self.note_agent_alive(agent_id)

    def _broadcast_provisional(self, provisional: ProvisionalChat) -> None:
        """Push a provisional chat to every client, under the name it is shown by."""
        self._broadcaster.broadcast_provisional_chat_created(self._provisional_as_shown(provisional))

    def _provisional_as_shown(self, provisional: ProvisionalChat) -> ProvisionalChatAsShown:
        with self._lock:
            title = self._title_override_by_chat.get(provisional.chat_id)
        held_sends = tuple(
            _held_send_snapshot(held.message_id, held.text, is_delivered=False) for held in provisional.held_sends
        )
        return ProvisionalChatAsShown(
            chat=provisional
            if title is None
            else provisional.model_copy_update(to_update(provisional.field_ref().name, title)),
            held_sends=_authored_held_sends(held_sends, self._author_annotations_of(provisional.chat_id)),
        )

    def _author_annotations_of(self, chat_id: ChatId) -> tuple[AuthorAnnotation, ...]:
        """The chat's author annotations. Never called under ``_lock``: the author store takes a lock of its own,
        and foreign locks are never taken under this one (see ``get_chat_snapshots``)."""
        reader = self._author_annotations_reader
        return () if reader is None else reader(chat_id)

    def get_main_chat_id(self) -> ChatId | None:
        """The workspace's main chat (``main_chat.py``), or None while it has no chat to take it.

        The chat it names is kept while it is listed; when it is gone another takes it at once and
        is kept from then on. Until the agent list is read nothing is chosen, so a restart never
        moves the main chat off a chat that simply has not been listed yet.
        """
        with self._lock:
            stored = self._main_chat.read()
            if not self._is_agent_list_known:
                return stored
            # A main chat that was switched into a room keeps the star (section 7.6): only a chat that is gone
            # moves it, and the fallback still never falls to a room (``_main_chat_candidates_locked``).
            if stored is not None and (
                stored in self._provisional_chats
                or any(chat.chat_id == stored for _agent, chat in self._listed_chats_locked())
            ):
                return stored
            resolved = resolved_main_chat_id(stored, self._main_chat_candidates_locked())
            self._main_chat.write(resolved)
        return resolved

    def make_main_chat(self, chat_id: ChatId) -> bool:
        """Star ``chat_id`` as the workspace's main chat, and push the list that shows it; False when the chat
        cannot be the main chat (a helper another agent started, a room, or no chat this app lists)."""
        with self._lock:
            if not any(candidate.chat_id == chat_id for candidate in self._main_chat_candidates_locked()):
                return False
            self._main_chat.write(chat_id)
        self._broadcast_chats_updated()
        return True

    def has_person_chat_other_than(self, chat_id: ChatId) -> bool:
        """Whether a chat a person talks to exists besides ``chat_id``: a listed agent chat that no agent started,
        or an agent chat that is not on an agent yet (awaiting its first send, being created, or failed)."""
        with self._lock:
            if any(
                chat.chat_id != chat_id for agent, chat in self._listed_chats_locked() if _is_person_agent_chat(agent)
            ):
                return True
            return any(
                provisional.chat_id != chat_id and provisional.kind is not ChatKind.ROOM
                for provisional in self._provisional_chats.values()
            )

    def _main_chat_candidates_locked(self) -> list[MainChatCandidate]:
        """The chats that can be the main chat: every listed chat a user started that is not a room (make-main
        never picks a room, though the main chat may be switched into one), and every chat still provisional; none
        that a key points at, a key's first chat while it is created included. Lock held."""
        last_messaged = self._message_stamps.read()
        recurring_chat_ids = frozenset(entry.chat_id for entry in self._keyed_chats_locked().chats.values())
        candidate_ids = [
            chat.chat_id
            for agent, chat in self._listed_chats_locked()
            if _is_person_agent_chat(agent) and chat.chat_id not in recurring_chat_ids
        ]
        candidate_ids.extend(
            chat_id
            for chat_id in self._provisional_chats
            if chat_id not in candidate_ids and chat_id not in recurring_chat_ids
        )
        return [
            MainChatCandidate(
                chat_id=chat_id,
                seeded_at=self._seeded_at_locked(chat_id),
                last_messaged_at=last_messaged.get(chat_id),
            )
            for chat_id in candidate_ids
        ]

    def _seeded_at_locked(self, chat_id: ChatId) -> datetime | None:
        record = self._chat_record_by_id.get(chat_id)
        return record.agents[0].started_at if record is not None and record.is_seeded else None

    def _snapshot_as_shown(self, snapshot: ChatSnapshot) -> ChatSnapshot:
        with self._lock:
            title = self._title_override_by_chat.get(snapshot.chat_id)
            awaiting = self._awaiting_chat_ids_locked(snapshot.chat_id, time.monotonic())
            resent_sends = self._resent_sends_by_chat.get(snapshot.chat_id, ())
        annotations = self._author_annotations_of(snapshot.chat_id)
        active_agent = snapshot.active_agent
        handoff = snapshot.handoff
        return snapshot.model_copy_update(
            to_update(snapshot.field_ref().title, snapshot.title if title is None else title),
            to_update(snapshot.field_ref().awaiting_chat_ids, awaiting),
            to_update(snapshot.field_ref().participants, participant_keys_of(annotations)),
            to_update(snapshot.field_ref().resent_sends, resent_sends),
            to_update(
                snapshot.field_ref().active_agent,
                active_agent.model_copy_update(
                    to_update(
                        active_agent.field_ref().queued_messages,
                        _authored_queue(active_agent.queued_messages, annotations),
                    )
                ),
            ),
            to_update(
                snapshot.field_ref().handoff,
                None
                if handoff is None
                else handoff.model_copy_update(
                    to_update(handoff.field_ref().held_sends, _authored_held_sends(handoff.held_sends, annotations))
                ),
            ),
        )

    def note_send_begun(self, agent_id: str) -> float:
        """Close the fold of the chat's resent sends, since a copy landing from here on may be this send's own,
        and return the time to record this send under should it be sent again."""
        now = time.time()
        with self._lock:
            chat_id = self._chat_id_of_agent_locked(agent_id)
            self._resent_sends_by_chat[chat_id] = tuple(
                send
                if send.closed_at is not None
                else send.model_copy_update(to_update(send.field_ref().closed_at, now))
                for send in self._resent_sends_by_chat.get(chat_id, ())
            )
        return now - TRANSCRIPT_CLOCK_SLACK_SECONDS

    def note_resent_send(self, agent_id: str, text: str, sent_after: float) -> None:
        """Record a message delivered by a second send, for the "Sent again" line every window of the chat shows."""
        with self._lock:
            chat_id = self._chat_id_of_agent_locked(agent_id)
            kept = self._resent_sends_by_chat.get(chat_id, ())
            added = ResentSendSnapshot(text=text, sent_after=sent_after, closed_at=None)
            self._resent_sends_by_chat[chat_id] = (*kept, added)[-_RESENT_SENDS_KEPT_PER_CHAT:]
        _loguru_logger.info("A message to chat {} was sent again", chat_id)
        self._broadcast_chats_updated()

    def _awaiting_chat_ids_locked(self, chat_id: ChatId, now: float) -> tuple[ChatId, ...]:
        """The chats ``chat_id`` still waits on: a wait older than ``AWAITING_CHAT_TIMEOUT_SECONDS`` is dropped
        here, by the recompute every chat-list push runs, since no answer is coming. Lock held."""
        waiting = self._awaiting_by_chat.get(chat_id, ())
        kept = tuple(awaited for awaited in waiting if now - awaited.since < AWAITING_CHAT_TIMEOUT_SECONDS)
        if len(kept) != len(waiting):
            self._set_awaiting_locked(chat_id, kept)
        return tuple(awaited.chat_id for awaited in kept)

    def _set_awaiting_locked(self, chat_id: ChatId, waiting: tuple[_AwaitedChat, ...]) -> None:
        if waiting:
            self._awaiting_by_chat[chat_id] = waiting
        else:
            self._awaiting_by_chat.pop(chat_id, None)

    def note_chat_awaiting(self, chat_id: ChatId, asked_chat_id: ChatId) -> None:
        """A mention from ``chat_id`` went to ``asked_chat_id``; the chat waits for its answer, and its row says so.
        Asked again, the chat waits afresh: the timeout runs from the newest ask."""
        with self._lock:
            others = tuple(
                awaited for awaited in self._awaiting_by_chat.get(chat_id, ()) if awaited.chat_id != asked_chat_id
            )
            self._awaiting_by_chat[chat_id] = (*others, _AwaitedChat(chat_id=asked_chat_id, since=time.monotonic()))
        self._broadcast_chats_updated()

    def forget_chat_awaiting(self, chat_id: ChatId, asked_chat_id: ChatId) -> None:
        """The mention from ``chat_id`` never reached ``asked_chat_id`` (its send was refused): the chat no longer
        waits on it, while still waiting on any other chat it asked."""
        with self._lock:
            waiting = self._awaiting_by_chat.get(chat_id, ())
            remaining = tuple(awaited for awaited in waiting if awaited.chat_id != asked_chat_id)
            if len(remaining) == len(waiting):
                return
            self._set_awaiting_locked(chat_id, remaining)
        self._broadcast_chats_updated()

    def clear_chat_awaiting(self, chat_id: ChatId) -> None:
        """An agent answered into ``chat_id``: it waits on none."""
        with self._lock:
            removed = self._awaiting_by_chat.pop(chat_id, None)
        if removed is not None:
            self._broadcast_chats_updated()

    def show_automatic_title(self, chat_id: ChatId, title: str) -> None:
        """Show ``title`` for the chat at once, ahead of the rename that will make it its name; nothing while a rename
        a person or an agent chose is running for it."""
        with self._lock:
            if chat_id in self._chosen_renames_running_by_chat:
                return
            self._title_override_by_chat[chat_id] = title
            provisional = self._provisional_chats.get(chat_id)
        if provisional is not None:
            self._broadcast_provisional(provisional)
        self._broadcast_chats_updated()

    def clear_automatic_title(self, chat_id: ChatId) -> None:
        """Stop showing a title the rename did not carry; the chat reads as its own name again."""
        with self._lock:
            removed = self._title_override_by_chat.pop(chat_id, None)
            provisional = self._provisional_chats.get(chat_id)
        if removed is None:
            return
        if provisional is not None:
            self._broadcast_provisional(provisional)
        self._broadcast_chats_updated()

    # Agent-level: the tracked agents.

    def get_agents(self) -> list[AgentStateItem]:
        """Return current agent list."""
        with self._lock:
            return list(self._agents.values())

    def get_agent_by_id(self, agent_id: str) -> AgentStateItem | None:
        """Look up a single agent by ID."""
        with self._lock:
            return self._agents.get(agent_id)

    # Chat-level: the chats, their membership, and their snapshots.

    def refresh_chat_records(self) -> None:
        """Re-read the chat records from the store and push the chats they change."""
        record_by_chat_id = self._chat_record_store.read_all()
        with self._lock:
            self._chat_record_by_id = record_by_chat_id
            self._records_changed.notify_all()
        self._broadcast_chats_updated()

    def _record_naming_locked(self, agent_id: str) -> ChatRecord | None:
        """The record that names the agent, or None: a member (the first agent included, whose id is the
        chat's), or the successor a handoff is making, which is the chat's from its create on rather than
        a chat of its own while the record has yet to append it."""
        return next((record for record in self._chat_record_by_id.values() if record.names_agent(agent_id)), None)

    def _chat_id_of_agent_locked(self, agent_id: str) -> ChatId:
        """The chat an agent belongs to: the record that names it, else itself under the own-chat rule."""
        record = self._record_naming_locked(agent_id)
        return ChatId(agent_id) if record is None else record.chat_id

    def _is_chat_switching_locked(self, agent_id: str) -> bool:
        """Whether the agent's chat is switching agents, whose own steps stop and start them."""
        chat = self._resolve_chat_locked(self._chat_id_of_agent_locked(agent_id))
        return chat is not None and chat.transition is not None

    def _is_recorded_member_locked(self, agent_id: str) -> bool:
        return self._record_naming_locked(agent_id) is not None

    def _is_retired_member_locked(self, agent_id: str) -> bool:
        """Whether an agent is a member its chat has moved on from: its record's entry for it has ended. Unlike
        ``_is_archived_member_locked``, never the successor a handoff is still making, nor a retiring agent whose
        handoff has yet to stop it."""
        record = self._record_naming_locked(agent_id)
        entry = record.entry_for(agent_id) if record is not None else None
        return entry is not None and entry.ended_at is not None

    def _is_archived_member_locked(self, agent_id: str) -> bool:
        """Whether an agent is a record's other than the one its chat is read from: an archived member,
        or the successor a handoff is still making."""
        record = self._record_naming_locked(agent_id)
        if record is None:
            return False
        return _stand_in_active_agent_id(record) != agent_id

    def chat_id_of_agent(self, agent_id: str) -> ChatId:
        """The chat an agent's events belong to: the record naming it, else itself (the own-chat rule)."""
        with self._lock:
            return self._chat_id_of_agent_locked(agent_id)

    def transcript_chat_of_agent(self, agent_id: str) -> ChatId | None:
        """The chat whose transcript holds the agent's events: the record whose agents list it, else itself (the
        own-chat rule); None for the successor a switch is still making, which a read of its chat does not hold until
        the record appends it (``get_chat_segments``)."""
        with self._lock:
            record = self._record_naming_locked(agent_id)
        if record is None:
            return ChatId(agent_id)
        return record.chat_id if record.entry_for(agent_id) is not None else None

    def _resolve_chat_locked(self, chat_id: ChatId) -> _ResolvedChat | None:
        """A chat id's members and active agent, or None for an id that names no chat.

        A record answers for its chat; an id naming an agent some record holds as a member
        is that chat's, not a chat of its own, so it resolves to nothing here; any other id
        is an agent that is its own chat (the own-chat rule), whether or not it is tracked.
        """
        record = self._chat_record_by_id.get(chat_id)
        if record is not None:
            return _ResolvedChat(
                chat_id=chat_id,
                member_agent_ids=record.member_agent_ids,
                active_agent_id=_stand_in_active_agent_id(record),
                record=record,
            )
        if self._chat_id_of_agent_locked(str(chat_id)) != chat_id:
            return None
        return _ResolvedChat(
            chat_id=chat_id, member_agent_ids=(str(chat_id),), active_agent_id=str(chat_id), record=None
        )

    def _listed_chats_locked(self) -> list[tuple[AgentStateItem, _ResolvedChat]]:
        """Every chat the pages list, as its active agent and its resolution. Lock held.

        One entry per non-primary agent that is not an archived member: an agent a record
        names as anything but its active agent is excluded because the record names it,
        never because of an ``archived_at`` label (a bare ``mngr list`` hides no such agent).
        A record whose active agent is not tracked lists nothing.
        """
        listed: list[tuple[AgentStateItem, _ResolvedChat]] = []
        for agent in self._agents.values():
            if is_primary_agent(agent) or self._is_archived_member_locked(agent.id):
                continue
            chat_id = self._chat_id_of_agent_locked(agent.id)
            if chat_id in self._abandoned_creates:
                continue
            chat = self._resolve_chat_locked(chat_id)
            if chat is not None and chat.active_agent_id == agent.id:
                listed.append((agent, chat))
        return listed

    def get_chat_snapshots(self) -> list[ChatSnapshot]:
        """Every chat as the pages see it: one per chat, from its active agent.

        The agent snapshot is copied out under ``_lock``, but ``shoulder_tap_available``
        is computed AFTER releasing it, so no harness session is called under ``_lock``: a
        queue tracker's mutating methods publish back into this manager
        (``update_queued_messages``) while still holding THEIR lock.
        """
        with self._lock:
            listed = self._listed_chats_locked()
            pending_by_agent = {
                agent.id: bool(self._pending_permission_ids_by_agent.get(agent.id)) for agent, _chat in listed
            }
            connecting_by_agent = {agent.id: self._is_connecting_locked(agent.id) for agent, _chat in listed}
            waking_by_agent = {agent.id: self._is_waking_up_locked(agent.id) for agent, _chat in listed}
            resending = set(self._pending_resends_after_sign_in_by_agent)
            tasks_by_chat = dict(self._background_tasks_by_chat)
            compaction_cause_by_agent = {
                agent.id: self._compaction_cause_by_agent.get(agent.id) for agent, _chat in listed
            }
            interrupted_by_agent = {
                agent.id: self._is_interrupted_locked(agent.id, connecting_by_agent[agent.id])
                for agent, _chat in listed
            }
        last_messaged = self._message_stamps.read()
        last_replied = self._reply_stamps.read()
        return [
            self._snapshot_as_shown(
                chat_snapshot_for_active_agent(
                    agent,
                    chat,
                    pending_by_agent[agent.id],
                    self._shoulder_tap_available(agent),
                    connecting_by_agent[agent.id],
                    waking_by_agent[agent.id],
                    agent.id in resending,
                    self._limit_retries.armed_retry(chat.chat_id),
                    last_messaged.get(chat.chat_id),
                    last_replied.get(chat.chat_id),
                    tasks_by_chat.get(chat.chat_id, ()),
                    compaction_cause_by_agent[agent.id],
                    interrupted_by_agent[agent.id],
                )
            )
            for agent, chat in listed
        ]

    def get_chat_snapshot(self, chat_ref: str) -> ChatSnapshot | None:
        """One chat's snapshot, or None when no listed chat has that id (a provisional chat included)."""
        snapshot = self._chat_snapshot_by_its_own_name(chat_ref)
        return None if snapshot is None else self._snapshot_as_shown(snapshot)

    def _chat_snapshot_by_its_own_name(self, chat_ref: str) -> ChatSnapshot | None:
        """``get_chat_snapshot`` under the chat's own name, ignoring a title shown ahead of its rename."""
        parsed = parse_chat_ref(chat_ref)
        if parsed is None:
            return None
        with self._lock:
            chat = self._resolve_chat_locked(parsed)
            agent = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
            is_pending = agent is not None and bool(self._pending_permission_ids_by_agent.get(agent.id))
            is_connecting = agent is not None and self._is_connecting_locked(agent.id)
            is_waking_up = agent is not None and self._is_waking_up_locked(agent.id)
            is_resending = agent is not None and agent.id in self._pending_resends_after_sign_in_by_agent
            background_tasks = () if chat is None else self._background_tasks_by_chat.get(chat.chat_id, ())
            compaction_cause = None if agent is None else self._compaction_cause_by_agent.get(agent.id)
            is_interrupted = agent is not None and self._is_interrupted_locked(agent.id, is_connecting)
        if chat is None or agent is None or is_primary_agent(agent):
            return None
        return chat_snapshot_for_active_agent(
            agent,
            chat,
            is_pending,
            self._shoulder_tap_available(agent),
            is_connecting,
            is_waking_up,
            is_resending,
            self._limit_retries.armed_retry(chat.chat_id),
            self._message_stamps.read().get(chat.chat_id),
            self._reply_stamps.read().get(chat.chat_id),
            background_tasks,
            compaction_cause,
            is_interrupted,
        )

    def get_active_agent_info(self, chat_id: ChatId) -> AgentInfo | None:
        """The agent a chat currently runs on (with its resolved dirs), or None for an id that names no chat."""
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
        if chat is None or chat.active_agent_id is None:
            return None
        return self.get_agent_info_by_id(chat.active_agent_id)

    def opening_event_id_of_switch(self, chat_id: ChatId, retiring_seq: int) -> str | None:
        """The id of the switch event the chat's transcript holds, or will hold once the record has moved, for the
        switch that retired ``retiring_seq``, which a recurrence's ``started`` answer opens on; None when no agent mngr
        lists precedes the successor, whose segment then begins the read. Decided as the live stream decides it
        (``switch_event_id``)."""
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
        if record is None:
            segment_seqs = (1,) if self.get_agent_info_by_id(chat_id) is not None else ()
        else:
            segment_seqs = tuple(
                entry.seq
                for entry in record.agents
                if is_seed_entry(entry) or self.get_agent_info_by_id(entry.agent_id) is not None
            )
        return switch_event_id(chat_id, segment_seqs, retiring_seq)

    def get_chat_segments(self, chat_id: ChatId) -> list[ChatSegmentInfo] | None:
        """The chat's agents as its transcript reads them, in order, or None for an id that names no chat.

        A chat with no record is one segment, its agent's. A record's member that mngr no
        longer knows contributes no segment (the transcript has a gap there, and says so in
        the log, unless a key points at the chat, whose oldest recurrences pruning destroys);
        a record whose active agent is unknown is no chat at all. A seeded chat's
        seed (``chat_seed.py``) is its first segment, read from the chat's own folder, and its
        only one while the chat waits for the first message that launches an agent, and while
        that agent, on the record from before its create (``create_chat``), is not listed yet.
        """
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            is_recurring = self._recurring_chat_key_locked(chat_id) is not None
        if chat is None:
            return None
        if chat.active_agent_id is None:
            if chat.record is None or not chat.record.is_seed_only:
                return None
            return [self._seed_segment(chat.record)]
        if (
            chat.record is not None
            and chat.record.is_seeded
            and chat.record.mngr_agent_ids == (chat.active_agent_id,)
            and self.get_agent_info_by_id(chat.active_agent_id) is None
        ):
            return [self._seed_segment(chat.record)]
        if chat.record is None:
            agent_info = self.get_agent_info_by_id(chat.active_agent_id)
            if agent_info is None:
                return None
            return [ChatSegmentInfo(agent=agent_info, seq=1, is_active=True, recorded_event_count=None, ended_at=None)]
        segments: list[ChatSegmentInfo] = []
        for entry in chat.record.agents:
            if is_seed_entry(entry):
                segments.append(self._seed_segment(chat.record))
                continue
            agent_info = self.get_agent_info_by_id(entry.agent_id)
            if agent_info is None:
                if entry.agent_id == chat.active_agent_id:
                    return None
                if not is_recurring:
                    _loguru_logger.warning(
                        "Chat {} names agent {} (seq {}) that mngr no longer lists; its segment is skipped",
                        chat_id,
                        entry.agent_id,
                        entry.seq,
                    )
                continue
            is_active = entry.agent_id == chat.active_agent_id
            segments.append(
                ChatSegmentInfo(
                    agent=agent_info,
                    seq=entry.seq,
                    is_active=is_active,
                    recorded_event_count=None if is_active else entry.final_event_count,
                    ended_at=None if is_active else entry.ended_at,
                    opening_message_id=entry.opening_message_id,
                    opening_message=entry.opening_message,
                    is_fresh_start=entry.is_fresh_start,
                    started_at=entry.started_at,
                )
            )
        return segments

    def _seed_segment(self, record: ChatRecord) -> ChatSegmentInfo:
        """The seed segment of a seeded chat, as a pseudo-agent whose files are the chat's own folder."""
        seed = record.agents[0]
        return ChatSegmentInfo(
            agent=seed_agent_info(record.chat_id, self._chat_files_root / record.chat_id),
            seq=seed.seq,
            is_active=False,
            recorded_event_count=seed.final_event_count,
            ended_at=seed.ended_at,
        )

    def list_idle_recurring_chat_ids(self) -> list[ChatId]:
        """The chats a key points at, with no call of the key in flight, whose status, as the chat list reports it, is
        ``idle``: the OOM prioritizer places them first in the kill order. The status is trusted as it is answered
        for every chat. A call in flight is starting a recurrence, which a kill of its agent would fail."""
        with self._lock:
            keyed_chat_ids = {
                entry.chat_id for entry in self._keyed_chats_locked().chats.values() if entry.in_flight is None
            }
            return [
                chat.chat_id
                for agent, chat in self._listed_chats_locked()
                if chat.chat_id in keyed_chat_ids
                and _status_as_listed(chat, self._chat_status_locked(chat.chat_id, agent)) is ChatStatus.IDLE
            ]

    def get_chat_ids(self) -> list[ChatId]:
        """Ids of the chats the OOM prioritizer manages: user-facing chats only.

        Excludes workers (``agent_created=true``), the primary services agent
        (``is_primary=true``), and archived members of a chat; those keep their launch
        bands -- workers maximally expendable, the primary pinned -- so no UI activity
        moves their score. Remote agents are left in (they have no local pid, so the
        prioritizer's pid lookup skips them harmlessly).
        """
        with self._lock:
            return [
                chat.chat_id
                for agent, chat in self._listed_chats_locked()
                if agent.labels.get(AGENT_CREATED_LABEL_KEY) != "true"
            ]

    def restart_agents_on_account_in_background(self, account_id: str) -> None:
        """Restart the account's agents as `restart_agents_on_account` does, on its own thread, and return at once.

        The restart is `mngr start --restart` per bound agent, SERIALLY, with a 60s timeout
        each -- so an account with eight chats is eight minutes. The sign-in that triggers it
        holds the auth service's single lock for the whole of it, which every poll, submit and
        abort needs: the modal cannot even be closed, because the DELETE blocks too, and each
        2s poll parks another Flask worker behind the lock.

        Nothing waits on the answer. The flow is already committed and the user has already
        been told they are signed in; the restart is what makes their existing chats usable
        again, and it is no less effective for happening a few seconds later.

        The agents are marked as resending before this returns, so each chat on the account says
        its refused message is on its way from the moment the sign-in lands, and no page offers
        to send it a second time.
        """
        agents = self._begin_resends_after_sign_in(account_id)
        is_started = False
        try:
            self._creation_cg.start_new_thread(
                target=self._restart_agents_after_sign_in,
                args=(agents,),
                name=f"reauth-restart-{account_id[:8]}",
                is_checked=False,
            )
            is_started = True
        finally:
            if not is_started:
                for agent_id, _name in agents:
                    self._end_resend_after_sign_in(agent_id)

    def restart_agents_on_account(self, account_id: str) -> int:
        """Restart every live agent bound to `account_id`. Returns how many were restarted.

        Re-authenticating is only worth doing if the chats on that account come back, and they
        do not on their own -- claude reads its settings env at process start, and nothing
        establishes that codex's daemon re-reads a swapped credential. One rule for every
        harness rather than a per-harness table built on untested assumptions: a restart after
        a deliberate sign-in is cheap, and guessing wrong the other way leaves a chat dead with
        nothing on screen to say why.

        Every agent bound to the account carries the label, not only the chats this app
        created: a worker, an automation, or a chat the Imbue Studio app started on the workspace's
        default account gets it from the create defaults (`create_defaults`), so they restart too.

        Only agents not known to be stopped are restarted (an unobserved one counts as live). A
        stopped one reads the new credentials whenever it next starts, and starting every old chat
        on the account at once (an account can carry dozens, which earlyoom may have shed to make
        room) can push the workspace past its memory limit.

        `--no-resume` for the same reason the queue actions use it: the agent's transcript is
        preserved by the harness itself, and a resume prompt would tell an agent that has not
        been asked anything to carry on with work it does not have.

        The primary services agent is never touched even if it somehow carries the label --
        restarting it tears down supervisord and every background service. Nor is an archived
        member of a chat: it keeps the ``account`` label it was created with, and a sign-in
        must not revive an agent its chat has moved on from.

        Once an agent is back, the message its sign-in failure refused is sent to it again
        (``_resend_turn_refused_for_sign_in``), so the user does not have to type it twice. Each
        resend runs on its own thread, since it waits for the restarted agent to take input.
        """
        return self._restart_agents_after_sign_in(self._begin_resends_after_sign_in(account_id))

    def _begin_resends_after_sign_in(self, account_id: str) -> list[tuple[str, str]]:
        """The live agents bound to the account, as (id, name), each marked as resending until its resend settles."""
        with self._lock:
            agents = [
                (agent.id, agent.name)
                for agent in self._agents.values()
                if account_id_of(agent.harness, agent.labels) == account_id
                and agent.labels.get("is_primary") != "true"
                and not self._is_archived_member_locked(agent.id)
                and not is_lifecycle_dead(agent.state)
            ]
            for agent_id, _name in agents:
                pending = self._pending_resends_after_sign_in_by_agent
                pending[agent_id] = pending.get(agent_id, 0) + 1
        if agents:
            self._broadcast_chats_updated()
        return agents

    def _end_resend_after_sign_in(self, agent_id: str) -> None:
        """Settle one of the agent's resends; called exactly once for each agent a begin returned."""
        with self._lock:
            remaining = self._pending_resends_after_sign_in_by_agent.get(agent_id, 0) - 1
            if remaining > 0:
                self._pending_resends_after_sign_in_by_agent[agent_id] = remaining
            else:
                self._pending_resends_after_sign_in_by_agent.pop(agent_id, None)
        if remaining == 0:
            self._broadcast_chats_updated()

    def _restart_agents_after_sign_in(self, agents: list[tuple[str, str]]) -> int:
        restarted = 0
        # The agents whose resend has been ended here or handed to a resend thread that ends it; the rest
        # end it here, even when a restart raises, so no chat is left saying its message is on its way.
        settled: set[str] = set()
        try:
            for agent_id, name in agents:
                result = run_local_command_modern_version(
                    command=[self._mngr_binary, "start", name, "--restart", "--no-resume"],
                    cwd=None,
                    is_checked=False,
                    timeout=60.0,
                )
                if result.returncode == 0:
                    restarted += 1
                    self._creation_cg.start_new_thread(
                        target=self._resend_turn_refused_for_sign_in,
                        args=(agent_id,),
                        name=f"reauth-resend-{name[:14]}",
                        is_checked=False,
                    )
                    settled.add(agent_id)
                else:
                    _loguru_logger.warning("Could not restart {} after re-auth: {}", name, result.stderr.strip()[:300])
                    settled.add(agent_id)
                    self._end_resend_after_sign_in(agent_id)
        finally:
            for agent_id, _name in agents:
                if agent_id not in settled:
                    self._end_resend_after_sign_in(agent_id)
        return restarted

    def _resend_turn_refused_for_sign_in(self, agent_id: str) -> None:
        with self._lock:
            resend_lock = self._resend_locks_by_agent.setdefault(agent_id, threading.Lock())
        try:
            with resend_lock:
                self._resend_refused_turn(
                    agent_id, lambda events: user_turns_refused(events, is_sign_in_failure), "after re-auth"
                )
        finally:
            self._end_resend_after_sign_in(agent_id)

    def _resend_refused_turn(
        self, agent_id: str, refused_of: Callable[[list[dict[str, Any]]], tuple[str, ...]], occasion: str
    ) -> None:
        """Send an agent the messages ``refused_of`` names in its transcript's tail; ``occasion`` says when, for the
        log.

        Read just before the send, so a message the user already sent again by hand
        is the transcript's last turn and is not sent a second time.

        Nothing is resent while the agent's chat is switching to another agent or account: the message
        route holds that chat's sends for the agent it lands on, and one delivered to the agent it is
        leaving would start a turn the switch does not account for. Nor once the chat has moved on
        from the agent (a switch that finished while the restarts ran): the switch carried the message.
        """
        capabilities = self._handoff_capabilities
        if capabilities is None:
            return
        agent_info = self.get_agent_info_by_id(agent_id)
        if agent_info is None:
            _loguru_logger.info("Not resending agent {}'s refused message: it is no longer known", agent_id)
            return
        with self._lock:
            chat = self._resolve_chat_locked(self._chat_id_of_agent_locked(agent_id))
            is_archived_member = self._is_archived_member_locked(agent_id)
        if chat is not None and chat.transition is not None:
            _loguru_logger.info("Not resending {}'s refused message: its chat is switching", agent_info.name)
            return
        if is_archived_member:
            _loguru_logger.info("Not resending {}'s refused message: its chat has moved on from it", agent_info.name)
            return
        reader = capabilities.ensure_watcher(agent_info)
        refused = refused_of(reader.get_tail_events(_REFUSAL_TAIL_EVENTS))
        for text in refused:
            seen_turn_ids = _ids_of_user_turns_saying(reader.get_tail_events(_REFUSAL_TAIL_EVENTS), text)
            message_id = uuid4().hex
            try:
                outcome = capabilities.deliver(agent_info, text, message_id)
            except (SendFailedError, AgentNotFoundError) as e:
                _loguru_logger.warning("Could not resend {}'s refused message {}: {}", agent_info.name, occasion, e)
                return
            if outcome is SendOutcome.WITHDRAWN:
                _loguru_logger.info("Stop took back {}'s resent message before it reached the agent", agent_info.name)
                return
            if not outcome.is_delivered:
                _loguru_logger.warning(
                    "Resending {}'s refused message {} did not land ({})", agent_info.name, occasion, outcome.value
                )
                return
            _loguru_logger.info("Resent {}'s refused message {} {}", agent_info.name, message_id, occasion)
            self._wait_for_resent_turn(agent_info, reader, text, seen_turn_ids)

    def arm_limit_retry(self, chat_id: ChatId, failed_event_id: str) -> ArmedLimitRetry:
        """Arm the chat's retry of the messages the usage-limit failure ``failed_event_id`` refused, to run once the
        limit resets (``limit_retry.py``), in place of any retry the chat had.

        Raises ``LimitRetryRefusedError`` unless the failure is a usage limit of the chat's active agent that says when
        it resets, at a time still to come, and is still the chat's latest such failure with a message it refused and
        no reply since: a retry of anything else would send what the user has moved on from.
        """
        if self._is_secondary:
            raise LimitRetryRefusedError("A preview cannot retry a chat's message; retry it from the live chat")
        capabilities = self._handoff_capabilities
        agent_info = self.get_active_agent_info(chat_id)
        if capabilities is None or agent_info is None:
            raise LimitRetryRefusedError(f"Chat '{chat_id}' has no agent to retry its message on")
        events = capabilities.ensure_watcher(agent_info).get_tail_events(_REFUSAL_TAIL_EVENTS)
        failure = next((event for event in events if event.get("event_id") == failed_event_id), None)
        if failure is None or not is_usage_limit_failure(failure):
            raise LimitRetryRefusedError(f"Chat '{chat_id}' has no usage-limit failure '{failed_event_id}'")
        resets_at = parse_iso_timestamp_to_epoch(failure.get("limit_resets_at"))
        if resets_at is None or resets_at <= time.time():
            raise LimitRetryRefusedError("The usage limit does not say when it resets, or has reset already")
        if not user_turns_refused_by_usage_limit(events, failed_event_id):
            raise LimitRetryRefusedError("The chat has moved on from that failure: there is nothing left to retry")
        retry = ArmedLimitRetry(
            agent_id=agent_info.id,
            failed_event_id=failed_event_id,
            resets_at=datetime.fromtimestamp(resets_at, tz=timezone.utc),
        )
        self._limit_retries.arm(chat_id, retry)
        _loguru_logger.info("Armed chat {}'s usage-limit retry for {}", chat_id, retry.due_at.isoformat())
        self._broadcast_chats_updated()
        return retry

    def disarm_limit_retry(self, chat_id: ChatId) -> None:
        """Call the chat's armed usage-limit retry off; a no-op for a chat with none."""
        if self._limit_retries.disarm(chat_id):
            _loguru_logger.info("Disarmed chat {}'s usage-limit retry", chat_id)
            self._broadcast_chats_updated()

    def _run_limit_retry(self, chat_id: ChatId, retry: ArmedLimitRetry) -> None:
        """Send the messages the usage limit refused, its reset now past, as a sign-in's resend does
        (``_resend_refused_turn``), so the two cannot send one message twice. Nothing is sent once the chat has moved
        on from the failure: a later message of the user's, a reply, or a switch to another agent."""
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            resend_lock = self._resend_locks_by_agent.setdefault(retry.agent_id, threading.Lock())
        if chat is None or chat.active_agent_id != retry.agent_id:
            _loguru_logger.info(
                "Not retrying chat {}'s message: it no longer runs on the agent the limit refused", chat_id
            )
            return
        with resend_lock:
            self._resend_refused_turn(
                retry.agent_id,
                lambda events: user_turns_refused_by_usage_limit(events, retry.failed_event_id),
                "after its usage limit reset",
            )

    def _wait_for_resent_turn(
        self,
        agent_info: AgentInfo,
        reader: TranscriptReader,
        text: str,
        seen_turn_ids: frozenset[str | None],
        timeout_seconds: float = _RESENT_TURN_LANDING_TIMEOUT_SECONDS,
    ) -> None:
        """Wait, briefly, for a delivered resend to reach the transcript: until it does, the chat's refused
        turn is still its newest, and ending the resend would have the page offer to send it again.

        A resend delivered while the agent is busy (the second of several, sent while it answers the first)
        waits in its harness queue and becomes a turn only when the agent takes it, so the wait goes on for
        as long as the message is queued."""
        deadline = time.monotonic() + timeout_seconds
        while not self._shutdown_event.is_set():
            if _has_new_user_turn_saying(reader.get_tail_events(_REFUSAL_TAIL_EVENTS), text, seen_turn_ids):
                return
            if self._is_queued_for_agent(agent_info.id, text):
                deadline = time.monotonic() + timeout_seconds
            if time.monotonic() >= deadline:
                _loguru_logger.warning(
                    "{}'s resent message did not reach its transcript within {}s; its chat may offer to send it again",
                    agent_info.name,
                    timeout_seconds,
                )
                return
            self._pause(_RESENT_TURN_LANDING_POLL_SECONDS)

    def _send_to_harness(
        self, agent_id: str, harness: HarnessType, text: str, is_resent_when_unsure: bool
    ) -> SendOutcome:
        """A file session's delivery (``send_message_kept_until_recorded``). Raises ``SendFailedError`` when refused."""
        delivery = delivered_or_raise(
            self.send_message_kept_until_recorded(agent_id, harness, text, is_resent_when_unsure)
        )
        match delivery:
            case SendDelivery.DELIVERED:
                return SendOutcome.OK
            case SendDelivery.RESENT:
                return SendOutcome.RESENT
            case _ as unreachable:
                assert_never(unreachable)

    def send_message_kept_until_recorded(
        self, agent_id: str, harness: HarnessType, text: str, is_resent_when_unsure: bool = True
    ) -> SendDelivery | SendFailure:
        """``send_message_to_agent``; for a harness that can lose a message with its process, the delivered message
        is kept until then, so it can be sent again should the process exit before the transcript holds it."""
        if not get_harness_spec(harness).resends_sends_lost_with_process:
            return self.send_message_to_agent(AgentId(agent_id), text, is_resent_when_unsure)
        sent_after = time.time() - TRANSCRIPT_CLOCK_SLACK_SECONDS
        stops_begun_before_send = self._stops_begun_of(AgentId(agent_id))
        result = self.send_message_to_agent(AgentId(agent_id), text, is_resent_when_unsure)
        if isinstance(result, SendDelivery):
            self._keep_unrecorded_send(agent_id, text, sent_after, stops_begun_before_send)
        return result

    def _keep_unrecorded_send(self, agent_id: str, text: str, sent_after: float, stops_begun_before_send: int) -> None:
        now = time.monotonic()
        with self._lock:
            if (
                agent_id in self._letting_go_counts_by_agent
                or self._stops_begun_by_agent.get(agent_id, 0) != stops_begun_before_send
            ):
                return
            kept = [
                send
                for send in self._unrecorded_sends_by_agent.get(agent_id, [])
                if now - send.sent_at < _UNRECORDED_SEND_KEPT_SECONDS
            ]
            kept.append(
                _UnrecordedSend(
                    text=text,
                    sent_after=sent_after,
                    sent_at=now,
                    is_resend=(agent_id, text) in self._lost_sends_being_resent,
                )
            )
            self._unrecorded_sends_by_agent[agent_id] = kept

    @contextmanager
    def letting_go_of_unrecorded_sends(self, agent_id: str) -> Generator[None, None, None]:
        """Scope a stop of the agent's turn or process (Stop taking its turn and queue back, the chat app stopping
        it): the messages delivered to it, before and during the scope, are not sent again when its process ends,
        and a send already in flight to it makes no more tries, since Stop hands such a message back to the user."""
        with self._lock:
            self._letting_go_counts_by_agent[agent_id] = self._letting_go_counts_by_agent.get(agent_id, 0) + 1
            self._stops_begun_by_agent[agent_id] = self._stops_begun_by_agent.get(agent_id, 0) + 1
            self._unrecorded_sends_by_agent.pop(agent_id, None)
        try:
            yield
        finally:
            with self._lock:
                self._unrecorded_sends_by_agent.pop(agent_id, None)
                remaining = self._letting_go_counts_by_agent.pop(agent_id) - 1
                if remaining > 0:
                    self._letting_go_counts_by_agent[agent_id] = remaining

    def _resend_sends_lost_with_exits(self, newly_dead_ids: set[str], states_by_id: Mapping[str, str]) -> None:
        """Send the agents whose processes just exited the messages they took but never wrote down.

        Only an exit counts: a process that crashed or was killed while its pane lives on. A deliberate stop,
        which takes the pane with it, lets the agent's messages go, as does a message kept too long.
        """
        now = time.monotonic()
        with self._lock:
            sends_by_agent = {
                agent_id: self._unrecorded_sends_by_agent.pop(agent_id, []) for agent_id in newly_dead_ids
            }
        for agent_id, sends in sends_by_agent.items():
            fresh = tuple(send for send in sends if now - send.sent_at < _UNRECORDED_SEND_KEPT_SECONDS)
            if fresh and states_by_id[agent_id] == EXITED_LIFECYCLE_STATE:
                self._creation_cg.start_new_thread(
                    target=self._resend_sends_lost_with_process,
                    args=(agent_id, fresh),
                    name=f"lost-send-{agent_id[-8:]}",
                    is_checked=False,
                )

    def _resend_sends_lost_with_process(self, agent_id: str, sends: tuple[_UnrecordedSend, ...]) -> None:
        """Send an agent whose process exited the messages among ``sends`` that its transcript does not hold.

        Read after the exit, so the transcript is final: a message it holds was taken, whatever became of its
        turn, and is not sent again. Nothing is sent to a chat that is switching or has moved on from the agent.
        A message lost a second time is left, or a process that keeps exiting would take it again and again.
        """
        capabilities = self._handoff_capabilities
        if capabilities is None:
            return
        agent_info = self.get_agent_info_by_id(agent_id)
        if agent_info is None:
            _loguru_logger.info("Not resending agent {}'s lost messages: it is no longer known", agent_id)
            return
        with self._lock:
            chat = self._resolve_chat_locked(self._chat_id_of_agent_locked(agent_id))
            is_archived_member = self._is_archived_member_locked(agent_id)
            resend_lock = self._resend_locks_by_agent.setdefault(agent_id, threading.Lock())
        if (chat is not None and chat.transition is not None) or is_archived_member:
            _loguru_logger.info("Not resending {}'s lost messages: its chat is switching or moved on", agent_info.name)
            return
        with resend_lock:
            events = capabilities.ensure_watcher(agent_info).get_all_events()
            for send in _sends_the_transcript_does_not_hold(events, sends):
                if send.is_resend:
                    _loguru_logger.warning(
                        "{}'s process exited again before writing down a resent message; it is not sent again",
                        agent_info.name,
                    )
                    continue
                if not self._resend_lost_send(capabilities, agent_info, send.text):
                    return

    def _resend_lost_send(self, capabilities: HandoffCapabilities, agent_info: AgentInfo, text: str) -> bool:
        """Deliver one message lost with its agent's process again; False when it did not land."""
        resent = (agent_info.id, text)
        with self._lock:
            self._lost_sends_being_resent.add(resent)
        try:
            outcome = capabilities.deliver(agent_info, text, uuid4().hex)
        except (SendFailedError, AgentNotFoundError) as e:
            _loguru_logger.warning(
                "Could not resend {}'s message lost when its process exited: {}", agent_info.name, e
            )
            return False
        finally:
            with self._lock:
                self._lost_sends_being_resent.discard(resent)
        if not outcome.is_delivered:
            _loguru_logger.warning(
                "Resending {}'s message lost when its process exited did not land ({})", agent_info.name, outcome.value
            )
            return False
        _loguru_logger.info("Resent {}'s message lost when its process exited", agent_info.name)
        return True

    def _is_queued_for_agent(self, agent_id: str, text: str) -> bool:
        """Whether the agent's harness queue holds ``text``."""
        with self._lock:
            agent = self._agents.get(agent_id)
            return agent is not None and any(
                queued.content.strip() == text.strip() for queued in agent.queued_messages
            )

    def record_presence(self, chat_id: ChatId, report: PresenceReport) -> None:
        """Record one chat page's presence report: has the chats re-tagged when it changed whether the chat is
        open or showing or carried a person's input, and marks the chat read in the Imbue Studio app when the report
        is what made someone watch it."""
        transition = self._oom_prioritizer.record_presence(chat_id, report)
        if transition.is_newly_watched:
            self._imbue_studio_notifications.mark_chat_read(chat_id)

    def notify_owner_mentioned(self, mentioned_in: ChatId, title: str, message: str) -> None:
        """Tell the Imbue Studio app's feed the owner was mentioned in ``mentioned_in`` (the multiplayer spec,
        section 7.4), as that chat's own agent, so the notification opens that chat and no other; a chat whose
        agent the app cannot post as sends nothing."""
        self._imbue_studio_notifications.notify_mention(mentioned_in, title, message)

    def report_sign_in_failures(self, chat_id: ChatId, events: list[dict[str, Any]]) -> None:
        """Tell the Imbue Studio app's feed when a live batch of ``chat_id``'s events starts a run of replies
        refused for want of a signed-in AI account; once per run, and recorded read there for anyone already
        watching the chat, who sees the sign-in action in the reply itself."""
        if not self._sign_in_failure_notices.record_live_events(chat_id, events):
            return
        _loguru_logger.info("Chat {} could not reply: its AI account is signed out; notifying the owner", chat_id)
        self._imbue_studio_notifications.notify_sign_in_needed(
            chat_id, SIGN_IN_NEEDED_TITLE, SIGN_IN_NEEDED_MESSAGE, tuple(self.chat_watchers(chat_id))
        )

    def read_streamed_reply(self, agent_id: str) -> StreamedReply | None:
        """The reply the agent's harness session is streaming over its live connection, or None.

        Reads only a session already built: a draft never brings one up.
        """
        with self._lock:
            session = self._session_by_agent.get(agent_id)
        return None if session is None else session.read_streamed_reply()

    def chat_watchers(self, chat_id: ChatId) -> list[str]:
        """The page instances watching the chat now (shown and focused, recently reported)."""
        return self._presence.watchers(chat_id)

    def current_agent_id_of_chat(self, chat_id: ChatId) -> str | None:
        """The tracked agent the chat runs on now; None for an id that names no chat, or a chat with no agent yet."""
        with self._lock:
            resolved = self._resolve_chat_locked(chat_id)
            if resolved is None or resolved.active_agent_id is None:
                return None
            return resolved.active_agent_id if resolved.active_agent_id in self._agents else None

    def record_message_sent(self, chat_id: ChatId) -> None:
        """Stamp a chat as just-messaged for the OOM prioritizer's recency ranking (and on disk, for the next restart)."""
        self._oom_prioritizer.record_message(chat_id)
        self._message_stamps.record(chat_id)

    def restart_busy_reason_for_chat(self, chat_id: ChatId) -> str | None:
        """What the chat's active agent is in the middle of (``restart_busy_reason``); None when it is idle.

        A chat or agent this manager cannot resolve counts as busy: an unattended restart must
        know the agent has ended its turn, not merely fail to see that it has not.
        """
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            agent_id = chat.active_agent_id if chat is not None else None
            tracker = self._activity_tracker_by_agent.get(agent_id) if agent_id else None
        if chat is None or not agent_id:
            return UNREADABLE_CHAT_BUSY_REASON
        # The observe-reported lifecycle trails a turn's start; the marker flips at once.
        is_active_marker_present = self._is_active_marker_present(agent_id, tracker)
        # A task the turn-end hook just recorded may not have reached the poller's cache yet.
        self._recompute_background_tasks(chat.chat_id)
        with self._lock:
            agent = self._agents.get(agent_id)
            if agent is None:
                return UNREADABLE_CHAT_BUSY_REASON
            return restart_busy_reason(
                agent.state,
                agent.activity_state,
                is_active_marker_present,
                bool(self._pending_permission_ids_by_agent.get(agent.id)),
                bool(self._connecting_message_ids_by_agent.get(agent.id)),
                bool(agent.queued_messages),
                any(
                    task.source is TaskSource.HARNESS for task in self._background_tasks_by_chat.get(chat.chat_id, ())
                ),
            )

    def has_pending_permission(self, chat_id: ChatId) -> bool:
        """Whether a permission request the chat's active agent filed is still awaiting the user's verdict."""
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            if chat is None or chat.active_agent_id is None:
                return False
            return bool(self._pending_permission_ids_by_agent.get(chat.active_agent_id))

    def get_opted_in_running_chat_agent_names(self) -> list[str]:
        """Names of the running chat agents whose chat has idle compaction on (``chat_autocompact.py``).

        A chat with no setting of its own reads the workspace default. A chat on a harness mngr
        cannot compact is left out: it has no Auto-compact row to turn the setting off with.
        """
        with self._lock:
            chat_id_by_agent_name = {
                agent.name: self._chat_id_of_agent_locked(agent.id)
                for agent in self._agents.values()
                if agent.labels.get(AGENT_CREATED_LABEL_KEY) != "true"
                and agent.labels.get("is_primary") != "true"
                and not is_lifecycle_dead(agent.state)
                and get_harness_spec(agent.harness).supports_compaction
            }
        if not chat_id_by_agent_name:
            return []
        default_state = self._default_autocompact_state()
        opted_in_names: list[str] = []
        for name, chat_id in chat_id_by_agent_name.items():
            state = read_autocompact_state(self._chat_files_root / chat_id)
            if (default_state if state is None else state).is_enabled:
                opted_in_names.append(name)
        return opted_in_names

    def get_provider_names_of_agents(self, agent_names: Sequence[str]) -> tuple[str, ...] | None:
        """The providers the named tracked agents are on, as the observe stream reported them; None while any of
        them has not been reported yet. A name several tracked agents share names the providers of them all."""
        with self._lock:
            agent_ids_by_name: dict[str, list[str]] = {}
            for agent in self._agents.values():
                agent_ids_by_name.setdefault(agent.name, []).append(agent.id)
            provider_names: set[str] = set()
            for name in agent_names:
                agent_ids = agent_ids_by_name.get(name)
                if not agent_ids:
                    return None
                for agent_id in agent_ids:
                    match = self._match_by_agent_id.get(agent_id)
                    if match is None:
                        return None
                    provider_names.add(str(match.provider_name))
        return tuple(sorted(provider_names))

    def get_harness_of_agent_named(self, agent_name: str) -> str | None:
        """The harness a tracked agent runs, by its name; None for a name no tracked agent has."""
        with self._lock:
            agent = next((agent for agent in self._agents.values() if agent.name == agent_name), None)
        return None if agent is None else agent.harness.value

    # Chat-level: switches (moving a chat to another harness or account; ``chat_handoffs.py`` and
    # ``chat_rebinds.py`` run the steps).

    def set_handoff_capabilities(self, capabilities: HandoffCapabilities) -> None:
        """Install what a handoff, a rebind or a resend (after a sign-in, or of a message lost with its process) needs
        from the app state.

        ``create_application`` calls this once, where the routes are; a manager built without
        the app (a test that never assembles it) refuses every switch and resends nothing.
        """
        self._handoff_capabilities = capabilities

    def set_pending_secret_request_ids_reader(self, reader: Callable[[ChatId], tuple[str, ...]]) -> None:
        """Install the reader of a chat's pending secret requests, which a recurrence's commit notes as abandoned."""
        self._pending_secret_request_ids_reader = reader

    def _pending_secret_request_ids(self, chat_id: ChatId) -> tuple[str, ...]:
        """The ids of the chat's pending secret requests; none when they cannot be read, which is logged."""
        reader = self._pending_secret_request_ids_reader
        if reader is None:
            return ()
        try:
            return reader(chat_id)
        except OSError as e:
            _loguru_logger.warning("Chat {}: its pending secret requests could not be read: {}", chat_id, e)
            return ()

    def get_handoff_state(self, chat_id: ChatId) -> HandoffState | None:
        """The chat's in-progress switch (a handoff or a rebind) as the wire carries it, or None while it is not converging."""
        with self._lock:
            return _transition_state_of(self._chat_record_by_id.get(chat_id))

    def wait_for_landed_switch(self, chat_id: ChatId, timeout: float) -> bool:
        """Wait out a handoff that has landed (its successor is the chat's agent and only the deliveries to it remain).

        True once the chat is not converging. False when it still is: the handoff had not landed (no wait), had
        not finished delivering at ``timeout``, or failed meanwhile; the caller then refuses the chat as converging.
        """
        with self._records_changed:
            self._records_changed.wait_for(
                lambda: not _has_landed(self._chat_record_by_id.get(chat_id)), timeout=timeout
            )
            return _transition_state_of(self._chat_record_by_id.get(chat_id)) is None

    @contextmanager
    def restarting_on_request(self, chat_id: ChatId) -> Generator[HandoffState | None, None, None]:
        """Scope a restart of the chat's agent that a request asked for. Yields the switch in flight on the chat, which
        refuses the restart; else None, and until the scope ends the restart is in flight, which refuses a recurrence
        call on the chat. The check and the registration are one hold of the lock, so no call is admitted between
        them."""
        with self._lock:
            switch = _transition_state_of(self._chat_record_by_id.get(chat_id))
            if switch is None:
                self._restarts_on_request_by_chat[chat_id] = self._restarts_on_request_by_chat.get(chat_id, 0) + 1
        try:
            yield switch
        finally:
            if switch is None:
                with self._lock:
                    remaining = self._restarts_on_request_by_chat.pop(chat_id) - 1
                    if remaining > 0:
                        self._restarts_on_request_by_chat[chat_id] = remaining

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
        """Continue a chat on ``account_id``, or as a room when ``kind`` says so: a rebind when the account is on
        the chat's own harness and lane and that harness can be rebound, else a handoff.

        Returns which it was, the phase the chat is in once draining is done, and the queued
        text draining returned for the composer. ``model_pick`` is the model the chat runs on
        once the switch lands, applied before ``message``: a handoff's successor, which starts on
        its harness's default without one, or a rebind's restarted agent, which keeps its own
        model without one. ``on_begun`` runs once the switch is written, before any page is told
        of it. Raises ``ChatConvergingError`` for a chat already converging, or one a recurrence is
        starting on, and ``HandoffError`` for a chat with no active agent, an unknown account, or the
        chat's own account.
        """
        target = _resolve_switch_target(account_id, kind)
        with self._lock:
            agent_state = self._movable_agent_locked(chat_id, target)
        if is_rebind_target(agent_state, target):
            phase, returned_block = self.begin_rebind(
                chat_id, account_id, message, message_id, origin, model_pick, on_begun=on_begun
            )
            return TransitionKind.REBIND, phase, returned_block
        phase, returned_block = self.begin_handoff(
            chat_id, account_id, message, message_id, origin, model_pick, kind, on_begun=on_begun
        )
        return TransitionKind.HANDOFF, phase, returned_block

    def begin_handoff(
        self,
        chat_id: ChatId,
        account_id: str,
        message: str,
        message_id: str,
        origin: HeldSendOrigin,
        model_pick: ModelPick | None = None,
        kind: ChatKind = ChatKind.AGENT,
        on_begun: Callable[[], None] | None = None,
    ) -> tuple[HandoffPhase, str]:
        """Start moving a chat to ``account_id`` on a new agent, or to a room when ``kind`` says so: write the
        handoff, drain the retiring agent, and run the rest.

        Returns the phase the chat is in once draining is done and the queued text draining
        returned for the composer. ``message`` is the successor's first message, held from
        this moment; empty holds nothing. ``model_pick`` is the model the successor runs on,
        applied before that message. A retiring agent that never received a user turn makes
        the handoff a fresh start: no summary is asked for and no prompt is written, so the
        successor begins as a new chat would, and so does a switch to a room, which takes no prompt (the
        multiplayer spec, section 7.6). ``on_begun`` runs once the handoff is written, before any page is told of
        it. Raises ``ChatConvergingError`` for a chat already converging and
        ``HandoffError`` when the chat has no active agent, the account is unknown or the chat's own, or a model is
        named beside a room (which runs on none). ``begin_switch`` decides between this and a rebind.
        """
        self._refuse_switch_in_secondary(chat_id)
        runner = self._handoff_runner()
        target = _resolve_switch_target(account_id, kind)
        # Refused before anything is written: a pick on a room's successor would fail the switch at its model step.
        if target.harness is HarnessType.ROOM and model_pick is not None:
            raise HandoffError("A switch to a room names no model")
        now = datetime.now(timezone.utc)
        # Resolved twice on purpose: the freshness read walks the retiring agent's transcript,
        # which must not happen under the lock, so the chat is re-resolved for the write.
        with self._lock:
            agent_state = self._movable_agent_locked(chat_id, target)
        is_fresh_start = target.harness is HarnessType.ROOM or self._is_fresh_start(agent_state)
        with self._lock:
            agent_state = self._movable_agent_locked(chat_id, target)
            handoff = self._open_handoff_locked(
                chat_id, agent_state, target, message, message_id, origin, now, model_pick, is_fresh_start
            )
        if on_begun is not None:
            on_begun()
        self._broadcast_chats_updated()
        if target.account is not None:
            _record_mru(target.account.id)
        _loguru_logger.info(
            "Chat {} is moving from {} to {} (account {})",
            chat_id,
            agent_state.harness.value,
            target.harness.value,
            target.account_id or "(none)",
        )
        try:
            returned_block = runner.drain(chat_id, handoff.handoff_id)
        except HandoffCancelledError:
            return HandoffPhase.DRAINING, ""
        # A cancel that landed while the queue was being drained leaves nothing to run; the
        # drained text still goes back with the answer, the one place left for it.
        if self.get_handoff_state(chat_id) is None:
            return HandoffPhase.DRAINING, returned_block
        self._spawn_handoff(chat_id, handoff.handoff_id, runner)
        return HandoffPhase.SUMMARIZING, returned_block

    def begin_rebind(
        self,
        chat_id: ChatId,
        account_id: str,
        message: str,
        message_id: str,
        origin: HeldSendOrigin,
        model_pick: ModelPick | None = None,
        on_begun: Callable[[], None] | None = None,
    ) -> tuple[HandoffPhase, str]:
        """Start moving a chat's agent to ``account_id`` in place (spec 6): write the rebind, drain the agent,
        and restart it on its own thread.

        Returns the phase the chat is in once draining is done and the queued text draining
        returned for the composer. ``model_pick`` is the model the agent runs on once it is back,
        applied before ``message``; without one it keeps its own. ``on_begun`` runs once the rebind
        is written, before any page is told of it. Raises ``ChatConvergingError``
        and ``HandoffError`` as ``begin_handoff`` does, plus ``HandoffError`` when the account is
        not one the agent can be rebound to (another harness or lane, or a harness that cannot be).
        """
        self._refuse_switch_in_secondary(chat_id)
        runner = self._rebind_runner()
        target = _resolve_switch_target(account_id, ChatKind.AGENT)
        now = datetime.now(timezone.utc)
        with self._lock:
            agent_state = self._movable_agent_locked(chat_id, target)
            if not is_rebind_target(agent_state, target):
                raise HandoffError(
                    f"Chat '{chat_id}' cannot change to account {target.account_id} in place; "
                    "it is on another harness or lane",
                    CANNOT_MOVE_TO_ACCOUNT_SENTENCE,
                    kind=CANNOT_MOVE_TO_ACCOUNT_KIND,
                    is_routine=True,
                )
            rebind = self._open_rebind_locked(
                chat_id, agent_state, target, message, message_id, origin, now, model_pick
            )
        if on_begun is not None:
            on_begun()
        self._broadcast_chats_updated()
        _record_mru(target.account_id)
        _loguru_logger.info(
            "Chat {} is moving agent {} from account {} to account {}",
            chat_id,
            agent_state.id,
            rebind.previous_account_id or "(none)",
            target.account_id,
        )
        try:
            returned_block = runner.drain(chat_id, rebind.rebind_id)
        except RebindCancelledError:
            return HandoffPhase.DRAINING, ""
        self._spawn_rebind(chat_id, rebind.rebind_id, runner)
        return HandoffPhase.RESTARTING, returned_block

    def _is_fresh_start(self, agent_state: AgentStateItem) -> bool:
        """Whether a handoff off ``agent_state`` carries no context: the agent never received a user turn.

        Read through the agent's transcript watcher, the same reader the summary's freshness
        rule uses. An agent whose transcript cannot be read is treated as having context, so
        the switch still asks it for a summary rather than dropping one it may have.
        """
        capabilities = self._require_switch_capabilities()
        agent_info = self.get_agent_info_by_id(agent_state.id)
        if agent_info is None:
            return False
        return not has_user_turn(capabilities.ensure_watcher(agent_info).get_all_events())

    def _movable_agent_locked(self, chat_id: ChatId, target: _SwitchTarget) -> AgentStateItem:
        """The tracked agent a chat may be moved off (or rebound), or the refusal (spec 5.2). Lock held."""
        chat = self._resolve_chat_locked(chat_id)
        agent_state = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
        if chat is None or agent_state is None:
            raise HandoffError(
                f"Chat '{chat_id}' has no active agent to move",
                CANNOT_MOVE_TO_ACCOUNT_SENTENCE,
                kind=CANNOT_MOVE_TO_ACCOUNT_KIND,
                is_routine=True,
            )
        if chat.transition is not None:
            raise ChatConvergingError(_converging_detail_of(chat.transition))
        if self._is_recurrence_call_in_flight_locked(chat_id):
            raise ChatConvergingError(_RECURRENCE_STARTING_DETAIL)
        if is_primary_agent(agent_state):
            raise HandoffError(
                "The workspace's services agent is not a chat",
                CANNOT_MOVE_TO_ACCOUNT_SENTENCE,
                kind=CANNOT_MOVE_TO_ACCOUNT_KIND,
                is_routine=True,
            )
        if target.account is None and agent_state.harness is HarnessType.ROOM:
            raise HandoffError(f"Chat '{chat_id}' is a room already", "This chat is a room already.", is_routine=True)
        if target.account is not None and account_id_of(agent_state.harness, agent_state.labels) == target.account.id:
            raise HandoffError(
                f"Chat '{chat_id}' already runs on account {target.account.id}",
                "This chat already runs on that account.",
                is_routine=True,
            )
        return agent_state

    def _open_handoff_locked(
        self,
        chat_id: ChatId,
        agent_state: AgentStateItem,
        target: _SwitchTarget,
        message: str,
        message_id: str,
        origin: HeldSendOrigin,
        now: datetime,
        model_pick: ModelPick | None,
        is_fresh_start: bool,
    ) -> ChatHandoffRecord:
        """Write the chat's handoff entry in the draining phase, with the trigger message (when there is one)
        as its first held send; a chat that is still its one agent gets its record here. Lock held."""
        existing = self._chat_record_by_id.get(chat_id)
        record = existing if existing is not None else self._first_record_locked(chat_id, agent_state, now)
        retiring = record.agents[-1]
        successor_shape = _successor_shape_of(agent_state)
        held_sends = (
            (HeldSend(message_id=message_id, text=message, origin=origin, received_at=now),) if message else ()
        )
        handoff = ChatHandoffRecord(
            handoff_id=uuid4().hex,
            phase=HandoffPhase.DRAINING,
            started_at=now,
            target_lane=target.lane,
            target_account_id=target.account_id,
            target_harness=target.harness,
            retiring_seq=retiring.seq,
            next_agent_id=str(AgentId()),
            next_seq=retiring.seq + 1,
            chat_name=agent_state.name,
            chat_title=agent_state.labels.get("display_name") or agent_state.name,
            project_label=agent_state.labels.get("project", ""),
            trigger_message_id=message_id,
            trigger_text=message,
            held_sends=held_sends,
            model_pick=model_pick,
            is_fresh_start=is_fresh_start,
            successor_create_template=successor_shape.create_template,
            successor_labels=successor_shape.labels,
            successor_work_dir=successor_shape.work_dir,
        )
        self._write_record_locked(record.with_converging(handoff))
        return handoff

    def _open_rebind_locked(
        self,
        chat_id: ChatId,
        agent_state: AgentStateItem,
        target: _SwitchTarget,
        message: str,
        message_id: str,
        origin: HeldSendOrigin,
        now: datetime,
        model_pick: ModelPick | None,
    ) -> ChatRebindRecord:
        """Write the chat's rebind entry in the draining phase, with the trigger message (when there is one) as its
        first held send; a chat that is still its one agent gets its record here. Lock held."""
        existing = self._chat_record_by_id.get(chat_id)
        record = existing if existing is not None else self._first_record_locked(chat_id, agent_state, now)
        previous_account_id = account_id_of(agent_state.harness, agent_state.labels) or ""
        rebind = ChatRebindRecord(
            rebind_id=uuid4().hex,
            phase=HandoffPhase.DRAINING,
            started_at=now,
            target_lane=target.lane,
            target_account_id=target.account_id,
            target_harness=target.harness,
            target_label=target.label,
            agent_id=agent_state.id,
            previous_account_id=previous_account_id,
            previous_lane=_lane_of_account_label(previous_account_id),
            trigger_message_id=message_id,
            trigger_text=message,
            held_sends=(
                (HeldSend(message_id=message_id, text=message, origin=origin, received_at=now),) if message else ()
            ),
            model_pick=model_pick,
        )
        self._write_record_locked(record.with_converging(rebind))
        return rebind

    def _first_record_locked(self, chat_id: ChatId, agent_state: AgentStateItem, now: datetime) -> ChatRecord:
        """The record a chat gets at its first switch: its one agent so far, as seq 1, begun when mngr created it,
        or, for a key's chat still on recurrence 1, when that recurrence began, which the key's entry holds: when the
        agent took the opening message. Lock held."""
        account_label = account_id_of(agent_state.harness, agent_state.labels) or ""
        details = self._agent_details_by_id.get(agent_state.id)
        created_at = details.create_time if details is not None else now
        first_recurrence_start = self._first_recurrence_start_locked(chat_id)
        return ChatRecord(
            chat_id=chat_id,
            agents=(
                ChatAgentEntry(
                    seq=1,
                    agent_id=agent_state.id,
                    lane=_lane_of_account_label(account_label),
                    account_id=account_label,
                    harness=agent_state.harness,
                    started_at=first_recurrence_start if first_recurrence_start is not None else created_at,
                ),
            ),
        )

    def _first_recurrence_start_locked(self, chat_id: ChatId) -> datetime | None:
        """When a key's chat that is still on recurrence 1 began it, as the key's entry holds it; None for a chat no
        key points at, and for one on a later recurrence. Lock held."""
        recurring_chats = self._keyed_chats_locked()
        key = recurring_chats.key_for_chat(chat_id)
        entry = recurring_chats.chats.get(key) if key is not None else None
        return entry.started_at if entry is not None and entry.recurrence == 1 else None

    def cancel_handoff(self, chat_id: ChatId) -> str:
        """Call a handoff off while that is still possible (draining or summarizing; spec 5.6).

        The handoff entry is cleared (a first-handoff record with one agent is dropped, so the
        chat is its one agent again), the message that confirmed the switch is returned for
        the composer, and every other held send is delivered to the agent the chat stays on.
        Raises ``HandoffError`` when the chat is not converging and ``ChatConvergingError``
        once switching has begun, the point of no return, or when the switch is a rebind, which
        has no window to call it off in.
        """
        self._refuse_switch_in_secondary(chat_id)
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
            transition = record.converging if record is not None else None
            if record is None or transition is None:
                raise HandoffError(
                    f"Chat '{chat_id}' is not moving to another agent",
                    NOTHING_TO_CANCEL_SENTENCE,
                    kind=NOTHING_TO_CANCEL_KIND,
                    is_routine=True,
                )
            if isinstance(transition, ChatRebindRecord):
                raise ChatConvergingError(rebind_cancel_refused_detail(transition.target_label))
            if transition.phase in (HandoffPhase.SWITCHING, HandoffPhase.FAILED):
                raise ChatConvergingError(cancel_refused_detail(transition.target_harness))
            others = transition.held_sends_after_trigger()
            if len(record.agents) == 1:
                self._delete_record_locked(chat_id)
            else:
                self._write_record_locked(record.with_converging(None))
            retiring_id = record.agents[-1].agent_id
        self._broadcast_chats_updated()
        _loguru_logger.info("Chat {} stays on agent {}: its handoff was cancelled", chat_id, retiring_id)
        if others:
            self._creation_cg.start_new_thread(
                target=self._deliver_held_sends,
                args=(chat_id, retiring_id, others),
                name=f"handoff-cancel-{str(chat_id)[:14]}",
                is_checked=False,
            )
        return transition.trigger_text

    def _deliver_held_sends(self, chat_id: ChatId, agent_id: str, held_sends: tuple[HeldSend, ...]) -> None:
        """Hand the sends a cancelled handoff held to the agent the chat stayed on, in order."""
        capabilities = self._handoff_capabilities
        agent_info = self.get_agent_info_by_id(agent_id)
        if capabilities is None or agent_info is None:
            _loguru_logger.warning("Could not deliver {} held send(s) to agent {}", len(held_sends), agent_id)
            return
        for held in held_sends:
            deliver_held_send(self._held_send_delivery(), agent_info, held, chat_id)

    def retry_handoff(self, chat_id: ChatId, account_id: str, kind: ChatKind = ChatKind.AGENT) -> HandoffPhase:
        """Run a failed switch's last step again on ``account_id``, or as a room (spec 5.10, and spec 6 for a rebind).

        A failed handoff reruns its successor's create on any signed-in account, the stored
        prompt resent verbatim; a failed rebind reruns its restart on an account of the same
        harness and lane (its agent stays the chat's), or only its model pick when the restart
        already landed on that account. A handoff that failed after its successor
        was already adopted has only its deliveries left, and reruns them on the account it
        moved to. Raises ``HandoffError`` when the chat is not in the failed phase, the account
        is unknown, it is not one a rebind can move to, or it names another account for a
        handoff whose successor the chat already runs on.
        """
        # Refused before anything is written, so an unwired manager leaves the failed phase as it is.
        self._refuse_switch_in_secondary(chat_id)
        self._require_switch_capabilities()
        target = _resolve_switch_target(account_id, kind)
        discarded_successor_id: str | None = None
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
            transition = record.converging if record is not None else None
            if record is None or transition is None or transition.phase is not HandoffPhase.FAILED:
                raise HandoffError(
                    f"Chat '{chat_id}' has no failed switch to retry",
                    "This chat has no failed move to try again.",
                    is_routine=True,
                )
            if isinstance(transition, ChatRebindRecord):
                if transition.agent_id not in self._agents:
                    raise HandoffError(
                        f"Chat '{chat_id}' no longer has the agent its switch was restarting",
                        "This chat's agent is gone, so its move can't be tried again. Start a new chat instead.",
                        is_routine=True,
                    )
                if not _is_rebind_retry_target(transition, target):
                    raise HandoffError(
                        f"Chat '{chat_id}' can only retry its switch on an account of the same harness and lane; "
                        "start a new chat to move it elsewhere",
                        "Pick an account from the same provider to try again, or start a new chat to move this one "
                        "somewhere else.",
                        is_routine=True,
                    )
                # The pick survives: a rebind retry stays on the same harness and lane, whose models it named.
                retried_rebind = transition.model_copy_update(
                    to_update(transition.field_ref().phase, HandoffPhase.RESTARTING),
                    to_update(transition.field_ref().error, None),
                    to_update(transition.field_ref().failed_step, None),
                    to_update(transition.field_ref().target_lane, target.lane),
                    to_update(transition.field_ref().target_account_id, target.account_id),
                    to_update(transition.field_ref().target_label, target.label),
                )
                self._write_record_locked(record.with_converging(retried_rebind))
            else:
                # Once the successor is on the record it IS the chat's agent, and only the
                # deliveries are left: destroying it to create another under the same id would
                # take the chat's agent away and leave the create step skipped (its guard reads
                # the record's last entry), so the chat would list nothing at all. Such a retry
                # can only finish where the conversation already is.
                is_successor_adopted = record.agents[-1].agent_id == transition.next_agent_id
                is_target_changed = (
                    transition.target_account_id != target.account_id
                    or transition.target_harness is not target.harness
                )
                if is_successor_adopted and is_target_changed:
                    raise HandoffError(
                        f"Chat '{chat_id}' has already moved to its new agent; its switch can only be "
                        "retried on the account it moved to",
                        "This chat has already moved. Try again on the account it moved to.",
                        is_routine=True,
                    )
                # A successor an earlier attempt created (a pick that failed leaves one running)
                # is adopted by a retry on the same account, since the create step finds it
                # under the pre-minted id; a retry on another account destroys it first and
                # creates afresh under that id. A pick names a model of the harness it was made
                # for, so a retry on another harness drops it.
                if is_target_changed and transition.next_agent_id in self._agents:
                    discarded_successor_id = transition.next_agent_id
                retried_handoff = transition.model_copy_update(
                    to_update(transition.field_ref().phase, HandoffPhase.SWITCHING),
                    to_update(transition.field_ref().error, None),
                    to_update(transition.field_ref().failed_step, None),
                    to_update(transition.field_ref().target_lane, target.lane),
                    to_update(transition.field_ref().target_account_id, target.account_id),
                    to_update(transition.field_ref().target_harness, target.harness),
                    to_update(
                        transition.field_ref().model_pick,
                        transition.model_pick if target.harness is transition.target_harness else None,
                    ),
                )
                self._write_record_locked(record.with_converging(retried_handoff))
        self._broadcast_chats_updated()
        if target.account is not None:
            _record_mru(target.account.id)
        if discarded_successor_id is not None:
            self._discard_successor(chat_id, discarded_successor_id)
        _loguru_logger.info("Retrying the switch of chat {} on {}", chat_id, target.label)
        if isinstance(transition, ChatRebindRecord):
            self._spawn_rebind(chat_id, transition.rebind_id)
            return HandoffPhase.RESTARTING
        self._spawn_handoff(chat_id, transition.handoff_id)
        return HandoffPhase.SWITCHING

    def _discard_successor(self, chat_id: ChatId, successor_id: str) -> None:
        """Destroy the agent a failed attempt made under an id the chat will not use again: a handoff's
        successor once a retry moves the chat to another account, or a seeded chat's first agent
        whose create failed after mngr had provisioned it.

        Logged rather than raised when mngr refuses: the retry's create then meets the id in
        use and runs the half-made path, which destroys and creates again. Forgotten either
        way, and through ``remove_agent``, which also stops the trackers the successor was
        given when it was noted -- and which the retry's create must not find still tracking
        the id it is about to mint again.
        """
        try:
            self.destroy_agent_process(successor_id)
        except AgentDestroyError as e:
            _loguru_logger.warning(
                "Chat {}: could not discard successor {} before the retry: {}", chat_id, successor_id, e
            )
        self.remove_agent(successor_id)

    def apply_model_pick(self, agent_info: AgentInfo, pick: ModelPick) -> None:
        """Put a running agent on ``pick``: the model bar's own path, for an agent that has just come up.

        The pick is validated against the agent's option set, fetched fresh for a harness whose
        set is per agent (codex reads it off its daemon) and read from the catalog otherwise,
        then every axis is applied at once. Raises ``ModelPickRejectedError`` for a pick outside
        that set and ``ModelApplyError`` when the harness refused the switch, each with the reason
        the user sees. A per-agent set that could not be fetched is checked against the last set
        the agent was offered instead, and a pick outside that one is a ``ModelApplyError``: an
        agent just restarted on another account has not answered for its new set yet.
        """
        resolver = build_resolver(agent_info)
        session = self.get_or_create_session(agent_info)
        dynamic_options = resolver.list_offered_options()
        if dynamic_options:
            session.note_offered_options(dynamic_options)
        is_checked_against_last_offered = dynamic_options is not None and len(dynamic_options) == 0
        options = dynamic_options if dynamic_options else session.switch_options()
        try:
            validate_model_pick(options, pick.model_id, pick.effort, pick.fast)
        except InvalidModelPickError as e:
            if is_checked_against_last_offered:
                raise ModelApplyError(str(e)) from e
            raise ModelPickRejectedError(str(e)) from e
        identity = ModelIdentity(model_id=pick.model_id, effort=pick.effort, fast=pick.fast)
        result = resolver.switch(
            identity,
            frozenset(ModelAxis),
            lambda line: isinstance(self.send_message_to_agent(AgentId(agent_info.id), line), SendDelivery),
        )
        if not result.ok:
            raise ModelApplyError(result.detail or f"Failed to set the model for agent '{agent_info.name}'")
        self.refresh_model_choice(agent_info.id)

    def apply_launch_fast_mode(self, chat_id: ChatId, agent_info: AgentInfo) -> None:
        """Turn fast mode on for an agent that has just come up, when the chat launches fast and its harness
        takes fast mode as a switch rather than from the ``fast`` create template.

        Only the fast axis is switched, so the agent keeps the model and effort it launched on. A
        refused switch is logged and the agent runs at standard speed; the model bar shows that.
        """
        spec = get_harness_spec(agent_info.harness)
        if not spec.is_launch_fast_switched:
            return
        identity = launch_fast_identity(
            self.get_fast_mode_state(chat_id),
            read_model_identity(get_model_state_path(agent_info.harness, agent_info.agent_state_dir)),
        )
        if identity is None:
            return
        result = build_resolver(agent_info).switch(
            identity,
            frozenset({ModelAxis.FAST}),
            lambda line: isinstance(self.send_message_to_agent(AgentId(agent_info.id), line), SendDelivery),
        )
        if not result.ok:
            _loguru_logger.warning(
                "Chat {}: could not turn fast mode on for agent {}: {}", chat_id, agent_info.id, result.detail
            )
            return
        self.refresh_model_choice(agent_info.id)

    def hold_send(self, chat_id: ChatId, message_id: str, text: str, origin: HeldSendOrigin) -> HandoffPhase | None:
        """Hold a send while the chat converges; None when the chat is not converging.

        Idempotent on ``message_id``: a caller that retries after a 202 does not queue the
        message twice, the trigger message included once it has left the held list. Atomic
        with the runner's completion under the manager's lock, so a send can never land on a
        switch that has just finished.
        """
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
            transition = record.converging if record is not None else None
            if record is None or transition is None:
                return None
            is_already_held = (
                message_id == transition.trigger_message_id or transition.held_send_for(message_id) is not None
            )
            if not is_already_held:
                held = HeldSend(
                    message_id=message_id, text=text, origin=origin, received_at=datetime.now(timezone.utc)
                )
                self._write_record_locked(
                    record.with_converging(
                        transition.model_copy_update(
                            to_update(transition.field_ref().held_sends, (*transition.held_sends, held))
                        )
                    )
                )
            return transition.phase

    def hold_send_for_chat_being_created(
        self, chat_id: ChatId, message_id: str, text: str, origin: HeldSendOrigin
    ) -> bool:
        """Hold a send to a chat whose create is running, for the agent it lands as; False when it is not being created.

        Idempotent on ``message_id``. Atomic with the create's completion under the manager's lock: a send
        held here is one the completion hands to the new agent, and one that comes after it finds the agent.
        Every page hears the held list through the provisional record, so one that was closed meanwhile
        shows the message on its return.
        """
        with self._lock:
            provisional = self._provisional_chats.get(chat_id)
            if provisional is None or provisional.phase is not ProvisionalChatPhase.CREATING:
                return False
            if any(held.message_id == message_id for held in provisional.held_sends):
                return True
            held = HeldSend(message_id=message_id, text=text, origin=origin, received_at=datetime.now(timezone.utc))
            provisional = provisional.model_copy_update(
                to_update(provisional.field_ref().held_sends, (*provisional.held_sends, held))
            )
            self._provisional_chats[chat_id] = provisional
        self._broadcast_provisional(provisional)
        return True

    def withdraw_sends_held_for_chat_being_created(self, chat_id: ChatId) -> tuple[str, ...] | None:
        """Take back the sends held for a chat whose create is running, for Stop to return to the composer; None
        when the chat is not being created. The create goes on, and its agent lands with nothing to deliver."""
        with self._lock:
            provisional = self._provisional_chats.get(chat_id)
            if provisional is None or provisional.phase is not ProvisionalChatPhase.CREATING:
                return None
            withdrawn = tuple(held.text for held in provisional.held_sends)
            provisional = provisional.model_copy_update(to_update(provisional.field_ref().held_sends, ()))
            self._provisional_chats[chat_id] = provisional
        if withdrawn:
            self._broadcast_provisional(provisional)
        return withdrawn

    def _handoff_runner(self) -> HandoffRunner:
        capabilities = self._require_switch_capabilities()
        deps = HandoffDeps(
            mngr_binary=self._mngr_binary,
            host_dir=self._host_dir,
            work_dir=Path(self._own_work_dir) if self._own_work_dir else Path.cwd(),
            chat_files_root=self._chat_files_root,
            prompt_template_path=self._prompt_template_path,
            shutdown_event=self._shutdown_event,
            read_record=self._read_chat_record,
            update_record=self._update_record_for_handoff,
            take_next_held_send=self._take_next_held_send,
            get_agent_state=self.get_agent_by_id,
            get_agent_info=self.get_agent_info_by_id,
            resolve_account=resolve_account,
            account_label=switch_account_label,
            workers_left_behind=self.workers_left_behind,
            deliver=self._deliver_unless_late_answer,
            report_undelivered=self._report_undelivered_held_send,
            apply_model=self.apply_model_pick,
            apply_launch_fast_mode=self.apply_launch_fast_mode,
            drain_to_composer=capabilities.drain_to_composer,
            ensure_watcher=capabilities.ensure_watcher,
            get_background_tasks=self._background_tasks_of_chat,
            stop_agent=self.stop_agent_process,
            destroy_agent=self.destroy_agent_process,
            note_agent_renamed=self._note_agent_renamed,
            note_agent_created=self._note_agent_created,
            build_create_command=self._build_successor_create_command,
            get_autocompact_state=self.get_autocompact_state,
            publish_switch=self._publish_switch,
            now=lambda: datetime.now(timezone.utc),
            monotonic=time.monotonic,
            sleep=self._pause,
        )
        return HandoffRunner.build(deps)

    def _rebind_runner(self) -> RebindRunner:
        capabilities = self._require_switch_capabilities()
        deps = RebindDeps(
            mngr_binary=self._mngr_binary,
            shutdown_event=self._shutdown_event,
            read_record=self._read_chat_record,
            update_record=self._update_record_for_rebind,
            take_next_held_send=self._take_next_held_send_for_rebind,
            get_agent_state=self.get_agent_by_id,
            get_agent_info=self.get_agent_info_by_id,
            resolve_account=resolve_account,
            account_dir=account_dir,
            account_label=switch_account_label,
            workers_left_behind=self.workers_left_behind,
            deliver=self._deliver_unless_late_answer,
            report_undelivered=self._report_undelivered_held_send,
            apply_model=self.apply_model_pick,
            drain_to_composer=capabilities.drain_to_composer,
            stop_agent=self.stop_agent_process,
            evict_watcher=self._evict_watcher,
            note_agent_relabeled=self._note_agent_relabeled,
            note_agent_alive=self.note_agent_alive,
            monotonic=time.monotonic,
            sleep=self._pause,
        )
        return RebindRunner.build(deps)

    def workers_left_behind(self, chat_id: ChatId, account_id: str) -> tuple[str, ...]:
        """The names of the workers the chat's agents launched that still run on ``account_id`` (``workers_on_account``)."""
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            # CLEANUP: the ids of the chat's agents match labels from before launches stamped the chat, which name
            # the launching agent; drop them once no workspace keeps a worker from before those stamps.
            lead_ids = {str(chat_id), *(chat.member_agent_ids if chat is not None else ())}
            agents = tuple(self._agents.values())
        return workers_on_account(agents, lead_ids, account_id)

    def _refuse_switch_in_secondary(self, chat_id: ChatId) -> None:
        """Refuse every switch verb in a secondary chat: a switch writes the chat's record, and a
        secondary's records are a scratch copy the live chat never reads."""
        if self._is_secondary:
            raise HandoffError(
                f"Chat '{chat_id}' cannot change account from a preview; switch it from the live chat",
                "This chat can't be switched from here. Open the chat itself and switch it there.",
                is_routine=True,
            )

    def _require_switch_capabilities(self) -> HandoffCapabilities:
        capabilities = self._handoff_capabilities
        if capabilities is None:
            raise HandoffError(
                "This chat app cannot move a chat between agents or accounts: switches are not wired",
                "This chat can't be switched from here. Open the chat itself and switch it there.",
                is_routine=True,
            )
        return capabilities

    def _held_send_delivery(self) -> HeldSendDelivery:
        return HeldSendDelivery(
            deliver=self._deliver_unless_late_answer,
            sleep=self._pause,
            is_stopping=self._shutdown_event.is_set,
            report_undelivered=self._report_undelivered_held_send,
        )

    def _kept_send_delivery(self, capabilities: HandoffCapabilities, chat_id: ChatId) -> HeldSendDelivery:
        """How a send kept for a chat being created reaches the agent it landed as: the first one a seeded chat's
        agent takes carries the conversation the chat opened on when its launch brought none, as that send does
        through the message route (``carry_pending_seed``). A late answer is dropped first, as every held send's is
        (``_deliver_unless_late_answer``), so the conversation goes with the next send instead."""
        delivery = self._held_send_delivery()
        return delivery.model_copy_update(
            to_update(
                delivery.field_ref().deliver,
                lambda agent_info, text, message_id: self._deliver_carrying_pending_seed(
                    capabilities, chat_id, agent_info, text, message_id
                ),
            )
        )

    def _deliver_carrying_pending_seed(
        self, capabilities: HandoffCapabilities, chat_id: ChatId, agent_info: AgentInfo, text: str, message_id: str
    ) -> SendOutcome:
        if self.drop_late_answer(chat_id, text):
            return SendOutcome.OK
        return self.carry_pending_seed(
            chat_id, agent_info.harness, text, lambda carried: capabilities.deliver(agent_info, carried, message_id)
        )

    def _report_undelivered_held_send(self, chat_id: ChatId, message_id: str, detail: str, kind: str) -> None:
        """Tell the pages a held send never reached its agent, so the one that sent it hands it back."""
        self._broadcaster.broadcast_held_send_failed(chat_id, message_id, detail, kind)

    def _pause(self, seconds: float) -> None:
        """A wait paced by the shutdown event, so a stop interrupts a handoff's summary wait at once."""
        self._shutdown_event.wait(timeout=seconds)

    def _spawn_handoff(self, chat_id: ChatId, handoff_id: str, runner: HandoffRunner | None = None) -> None:
        """Run the handoff's remaining phases on their own thread (the creation group's, like a create)."""
        active_runner = runner if runner is not None else self._handoff_runner()
        self._creation_cg.start_new_thread(
            target=active_runner.run,
            args=(chat_id, handoff_id),
            name=f"handoff-{str(chat_id)[:14]}",
            is_checked=False,
        )

    def _spawn_rebind(self, chat_id: ChatId, rebind_id: str, runner: RebindRunner | None = None) -> None:
        """Run the rebind's remaining phases on their own thread (the creation group's, like a create)."""
        active_runner = runner if runner is not None else self._rebind_runner()
        self._creation_cg.start_new_thread(
            target=active_runner.run,
            args=(chat_id, rebind_id),
            name=f"rebind-{str(chat_id)[:14]}",
            is_checked=False,
        )

    def _recurrence_runner(self) -> RecurrenceRunner:
        deps = RecurrenceDeps(
            mngr_binary=self._mngr_binary,
            work_dir=Path(self._own_work_dir) if self._own_work_dir else Path.cwd(),
            shutdown_event=self._shutdown_event,
            update_record=self._update_record_for_handoff,
            take_next_held_send=self._take_next_held_send,
            get_agent_state=self.get_agent_by_id,
            get_agent_info=self.get_agent_info_by_id,
            resolve_account=resolve_account,
            deliver=self._deliver_unless_late_answer,
            report_undelivered=self._report_undelivered_held_send,
            apply_model=self.apply_model_pick,
            apply_launch_fast_mode=self.apply_launch_fast_mode,
            ensure_watcher=self._watch_through_switch_capabilities,
            stop_agent=self.stop_agent_process,
            destroy_agent=self.destroy_agent_process,
            note_agent_renamed=self._note_agent_renamed,
            note_agent_created=self._note_agent_created,
            build_create_command=self._build_successor_create_command,
            get_autocompact_state=self.get_autocompact_state,
            publish_switch=self._publish_switch,
            now=lambda: datetime.now(timezone.utc),
            sleep=self._pause,
            read_record=self._read_chat_record,
            opening_event_id_of_switch=self.opening_event_id_of_switch,
            read_model_pick=self._recorded_model_pick,
            wait_for_sends_to_land=self._wait_for_sends_to_land,
            monotonic=time.monotonic,
            opening_acceptance_seconds=self._opening_acceptance_seconds,
            end_runners=self._end_runners_of_chat,
            remove_agent=self.remove_agent,
            deliver_to_agent=self._deliver_held_sends,
            close_replacement_started=self._close_replacement_started,
            leave_commit_unfinished=self._leave_recurrence_commit_unfinished,
            request_window=self._request_recurrence_window,
            stop_workers=self._stop_workers_of_ended_recurrences,
            prune=self._prune_recurrences,
            pending_permission_requests_before=self._pending_permission_requests_before,
            pending_secret_requests=self._pending_secret_request_ids,
            note_abandoned_requests=self._note_abandoned_requests,
            close_undone_replacement=self._close_undone_replacement,
            end_call=self._end_recurrence_call,
            leave_undo_stuck=self._leave_recurrence_undo_stuck,
            close_call_of_deleted_chat=self._close_recurrence_call_of_deleted_chat,
            create_chat=self._create_recurring_chat,
            wait_for_chat_creation=lambda chat_id: self.wait_for_chat_creation(chat_id, timeout=None),
            record_message_sent=self.record_message_sent,
            close_started=self._close_started_recurrence,
            discard_created_chat=self._discard_recurring_chat_create,
            remove_first_call_entry=self._remove_first_call_entry,
            close_undone_first_call=self._close_undone_first_recurrence_call,
        )
        return RecurrenceRunner.build(deps)

    def _create_recurring_chat(self, call: RecurrenceCall, chat_id: ChatId) -> None:
        self.create_chat(
            call.recipe.title,
            account_id=call.account or "",
            message=call.opening_message,
            labels=call.recipe.labels,
            create_template=call.recipe.template,
            recurring_chat_id=chat_id,
        )

    def _recurring_chats_locked(self) -> RecurringChatsFile:
        """The pointer file as this process last read or wrote it, for whatever answers a recurring chats' route or
        changes an entry. Lock held.

        Raises ``UnreadableRecurringChatsError`` when the read at build failed.
        """
        recurring_chats = self._recurring_chats
        if isinstance(recurring_chats, RecurringChatsError):
            raise UnreadableRecurringChatsError(str(recurring_chats))
        return recurring_chats

    def _keyed_chats_locked(self) -> RecurringChatsFile:
        """The pointer file for whatever only asks which chats a key points at, and what their entries hold: a file
        with no keys when the read at build failed, so that no chat is recurring then and no entry is there to
        write. Lock held."""
        recurring_chats = self._recurring_chats
        return RecurringChatsFile() if isinstance(recurring_chats, RecurringChatsError) else recurring_chats

    def drop_late_answer(self, chat_id: ChatId, text: str) -> bool:
        """Whether ``text``, as the chat's agent would be handed it, announces the answer to a request a previous
        recurrence of the chat left pending; such a message is dropped, and the request leaves the key's list. A
        write of the list that fails is logged, and the message is still dropped."""
        request_id = answered_request_id(text)
        if request_id is None:
            return False
        with self._lock:
            key = self._key_that_abandoned_request_locked(chat_id, request_id)
            if key is None:
                return False
            recurring_chats = self._keyed_chats_locked()
            entry = recurring_chats.chats[key]
            try:
                self._write_recurring_chats_locked(
                    recurring_chats.with_entry(key, entry_without_abandoned_request(entry, request_id))
                )
            except RecurringChatsError as e:
                _loguru_logger.error(
                    "Recurring chat {}: request {} stays listed as abandoned, the file could not be written: {}",
                    key,
                    request_id,
                    e,
                )
        _loguru_logger.info(
            "Chat {}: dropped the answer to request {}, which a previous recurrence left pending", chat_id, request_id
        )
        return True

    def is_request_of_a_previous_recurrence(self, chat_id: ChatId, request_id: str) -> bool:
        """Whether ``request_id`` names a permission or secret request a previous recurrence of the chat left pending,
        whose answer is a late one."""
        with self._lock:
            return self._key_that_abandoned_request_locked(chat_id, request_id) is not None

    def _key_that_abandoned_request_locked(self, chat_id: ChatId, request_id: str) -> RecurringChatKey | None:
        """The key that points at the chat when a previous recurrence of it left ``request_id`` pending, else None.
        Lock held."""
        recurring_chats = self._keyed_chats_locked()
        key = recurring_chats.key_for_chat(chat_id)
        entry = recurring_chats.chats[key] if key is not None else None
        if key is None or entry is None or request_id not in entry.abandoned_requests:
            return None
        return key

    def _recurring_chat_key_locked(self, chat_id: ChatId) -> RecurringChatKey | None:
        """The key that points at the chat, or None for a chat that is not recurring. Lock held."""
        return self._keyed_chats_locked().key_for_chat(chat_id)

    def _is_recurrence_call_in_flight_locked(self, chat_id: ChatId) -> bool:
        """Whether a call of ``new_recurrence`` is in flight on the chat, by the pointer file. Lock held."""
        recurring_chats = self._keyed_chats_locked()
        key = recurring_chats.key_for_chat(chat_id)
        return key is not None and recurring_chats.chats[key].in_flight is not None

    def _write_recurring_chats_locked(self, recurring_chats: RecurringChatsFile) -> None:
        """Persist the pointer file and make it the one the manager reads. Lock held."""
        self._recurring_chats_store.write(recurring_chats)
        self._recurring_chats = recurring_chats

    def _close_started_recurrence(
        self, key: RecurringChatKey, request_id: str, chat_id: ChatId, started_at: datetime
    ) -> None:
        """Close a call that started the chat's recurrence 1 at ``started_at``, and answer it under the names the chat
        has now.

        The answer is ``started`` even when the file cannot be written: the agent exists and has taken its opening
        message. The entry then stays in flight, for the settle to finish. A chat deleted after its agent took the
        opening message has no agent left to name, and the call is closed as one whose chat was deleted.
        """
        with self._lock:
            started = self._started_recurrence_locked(chat_id, first_recurrence_answer(chat_id))
            if started is not None:
                entry = entry_of_first_recurrence_started(request_id, started, started_at)
                self._write_started_entry_locked(key, entry, started)
                running = self._recurrence_calls_by_key.pop(key)
        if started is None:
            self._close_recurrence_call_of_deleted_chat(key, chat_deleted_while_starting())
            return
        self._request_recurrence_window(chat_id)
        running.answer.set_result(started)

    def _request_recurrence_window(self, chat_id: ChatId) -> None:
        """Ask for the chat's window again, a step of every recurrence's commit. Lock not held."""
        self._auto_open.request_open_again(chat_id)

    def _pending_permission_requests_before(self, chat_id: ChatId, next_agent_id: str) -> tuple[str, ...]:
        """The permission requests every agent of the recurrence before ``next_agent_id`` on the chat's record left
        pending.

        The pending requests are known only for an agent whose transcript was read since the chat app started, so
        each agent's is read first, through its watcher; a watcher built for that alone is let go again. Lock not
        held.
        """
        with self._lock:
            recurrences = self._recurrences_of_chat_locked(chat_id, excluded_agent_id=next_agent_id)
        last_recurrence = recurrences[-1] if recurrences else ()
        return tuple(
            request_id for agent_id in last_recurrence for request_id in self._read_pending_permissions(agent_id)
        )

    def _recurrences_of_chat_locked(
        self, chat_id: ChatId, excluded_agent_id: str | None = None
    ) -> tuple[tuple[str, ...], ...]:
        """The agents of the chat's record that mngr lists, but ``excluded_agent_id``, grouped into recurrences,
        oldest first. Lock held."""
        record = self._chat_record_by_id.get(chat_id)
        member_ids = (
            tuple(agent_id for agent_id in record.mngr_agent_ids if agent_id != excluded_agent_id)
            if record is not None
            else ()
        )
        labels_by_listed_agent_id = {
            agent_id: dict(self._agents[agent_id].labels) for agent_id in member_ids if agent_id in self._agents
        }
        return recurrences_of_agents(member_ids, labels_by_listed_agent_id)

    def _prune_recurrences(self, chat_id: ChatId) -> None:
        """Destroy, in one ``mngr destroy --force``, the agents mngr still lists of every recurrence of the chat older
        than the ended ones it keeps. The record keeps their entries. A failure, a destroy mngr could not even be
        started included, is logged and fails nothing. Lock not held."""
        with self._lock:
            pruned_ids = prunable_agent_ids(self._recurrences_of_chat_locked(chat_id), self._kept_recurrences)
        if not pruned_ids:
            return
        try:
            result = self._run_mngr_destroy(pruned_ids)
        except ConcurrencyGroupError as e:
            _loguru_logger.warning("Chat {}: its pruned recurrences' agents were not destroyed: {}", chat_id, e)
            return
        if result.returncode != 0:
            _loguru_logger.warning(
                "Chat {}: its pruned recurrences' agents were not destroyed (exit {}): {}",
                chat_id,
                result.returncode,
                result.stderr.strip(),
            )
            return
        _loguru_logger.info("Chat {}: pruned {} agent(s) of its oldest recurrences", chat_id, len(pruned_ids))
        for agent_id in pruned_ids:
            self.remove_agent(agent_id)

    def _read_pending_permissions(self, agent_id: str) -> tuple[str, ...]:
        """The agent's pending permission requests, its transcript read first; a watcher built for this is let go."""
        agent_info = self.get_agent_info_by_id(agent_id)
        if agent_info is None:
            return ()
        had_watcher = self._has_session_watcher(agent_id)
        try:
            self._watch_through_switch_capabilities(agent_info)
        except (HandoffError, OSError) as e:
            _loguru_logger.warning("Agent {}'s transcript could not be read for its pending requests: {}", agent_id, e)
        with self._lock:
            pending = tuple(sorted(self._pending_permission_ids_by_agent.get(agent_id, ())))
        if not had_watcher:
            self._evict_watcher(agent_id)
        return pending

    def _stop_workers_of_ended_recurrences(self, chat_id: ChatId) -> None:
        """Stop every worker an ended recurrence of the chat launched, each after the workers it launched: the workers
        of every agent of the chat's record but its active one (``workers_to_stop``). Run after a commit, so that no
        worker of the chat's ended recurrences runs on. A stop that fails is logged, a stop mngr could not even be
        started included, and the next is still tried. Lock not held."""
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
            agents = list(self._agents.values())
        if record is None:
            return
        active_id = record.agents[-1].agent_id
        ended_agent_ids = tuple(agent_id for agent_id in record.mngr_agent_ids if agent_id != active_id)
        names_by_id = {agent.id: agent.name for agent in agents}
        for worker_id in workers_to_stop(agents, ended_agent_ids):
            try:
                self._run_mngr_stop(names_by_id[worker_id])
            except (AgentStopError, ConcurrencyGroupError) as e:
                _loguru_logger.warning(
                    "Chat {}: worker {} of its previous recurrence was not stopped: {}", chat_id, worker_id, e
                )

    def _note_abandoned_requests(
        self, key: RecurringChatKey, handoff_id: str, abandoned_requests: tuple[str, ...]
    ) -> None:
        """Write the requests the previous recurrence left pending into the key's call in flight, the one of
        ``handoff_id``, for its commit to note wherever it runs. Raises ``RecurringChatsError`` when the file cannot be
        written, and ``HandoffCancelledError`` when the key's entry no longer names the call. Lock not held."""
        with self._lock:
            recurring_chats = self._recurring_chats_locked()
            entry = recurring_chats.chats.get(key)
            if entry is None or entry.in_flight is None or entry.in_flight.handoff_id != handoff_id:
                raise HandoffCancelledError(f"the recurring chat {key} no longer names the call")
            in_flight = entry.in_flight.model_copy_update(
                to_update(entry.in_flight.field_ref().abandoned_requests, abandoned_requests)
            )
            self._write_recurring_chats_locked(
                recurring_chats.with_entry(key, entry_with_call_in_flight(entry, in_flight))
            )

    def _close_replacement_started(
        self, key: RecurringChatKey, request_id: str, started: RecurrenceStarted, started_at: datetime
    ) -> None:
        """Close a call that replaced its chat's agent as started, the recurrence begun at ``started_at``, noting the
        requests its call in flight holds as abandoned, which it wrote down when it stopped the previous agent, and
        answer its callers.

        The answer is ``started`` even when the file cannot be written: the next agent has taken its opening message
        and the record lists it. The entry then stays in flight, for the settle to finish.
        """
        with self._lock:
            entry = self._recurring_chats_locked().chats[key]
            closed = entry_of_recurrence_started(
                entry,
                request_id,
                started.answer,
                started_at,
                entry.in_flight.abandoned_requests if entry.in_flight is not None else (),
            )
            self._write_started_entry_locked(key, closed, started)
            running = self._recurrence_calls_by_key[key]
        if not running.answer.done():
            running.answer.set_result(started)

    def _leave_recurrence_commit_unfinished(self, key: RecurringChatKey, started: RecurrenceStarted) -> None:
        """Answer a started call whose commit could not move the record, and let go of it. The key's entry stays in
        flight, so the settle finishes the commit, and a repeat of the request is answered by that settle.

        The requests the call wrote down as abandoned are noted in the key's list now: the recurrence has started,
        and a late answer to one of them must not reach its agent while the commit waits. A write that fails is
        logged; the settle's close notes them again."""
        with self._lock:
            running = self._recurrence_calls_by_key.pop(key)
            recurring_chats = self._keyed_chats_locked()
            entry = recurring_chats.chats.get(key)
            if entry is not None and entry.in_flight is not None and entry.in_flight.abandoned_requests:
                try:
                    self._write_recurring_chats_locked(
                        recurring_chats.with_entry(
                            key, entry_with_requests_abandoned(entry, entry.in_flight.abandoned_requests)
                        )
                    )
                except RecurringChatsError as e:
                    _loguru_logger.error(
                        "Recurring chat {}: the requests its unfinished commit abandons were not noted: {}", key, e
                    )
        if not running.answer.done():
            running.answer.set_result(started)

    def _write_started_entry_locked(
        self, key: RecurringChatKey, entry: RecurringChatEntry, started: RecurrenceStarted
    ) -> None:
        """Write the key's entry for a call that started a recurrence. When the file cannot be written the entry stays
        in flight, for the settle to close. Lock held."""
        try:
            self._write_recurring_chats_locked(self._recurring_chats_locked().with_entry(key, entry))
        except RecurringChatsError as e:
            _loguru_logger.error(
                "Recurring chat {}: recurrence {} of chat {} started, but the file could not be closed: {}",
                key,
                started.answer.recurrence,
                started.chat_id,
                e,
            )

    def _close_undone_replacement(self, key: RecurringChatKey, undo: RecurrenceUndo) -> UndoneReplacementClose:
        """Clear an undone call off the chat's record, then off the key's entry, keeping the undo's failure for a
        repeat. Each is written only while it still names the call, so a close tried again after a failed write
        finishes what is left.

        The record keeps its agents: a chat of one agent keeps a record of one, since dropping the record would
        remove the chat's folder, and the settings kept there.
        """
        with self._lock:
            closed = self._close_undone_replacement_locked(key, undo)
        self._broadcast_chats_updated()
        return closed

    def _close_undone_replacement_locked(self, key: RecurringChatKey, undo: RecurrenceUndo) -> UndoneReplacementClose:
        record = self._chat_record_by_id.get(undo.chat_id)
        held: tuple[HeldSend, ...] = ()
        if record is not None and record.handoff is not None and record.handoff.handoff_id == undo.handoff_id:
            try:
                self._write_record_locked(record_of_replacement_undone(record))
            except (ChatRecordError, OSError) as e:
                _loguru_logger.error(
                    "Recurring chat {}: the undone call could not be cleared off the record: {}", key, e
                )
                return UndoneReplacementClose(held_sends=(), is_closed=False)
            held = record.handoff.held_sends
        recurring_chats = self._recurring_chats_locked()
        entry = recurring_chats.chats.get(key)
        if entry is None or entry.in_flight is None or entry.in_flight.handoff_id != undo.handoff_id:
            return UndoneReplacementClose(held_sends=held, is_closed=True)
        if undo.is_chat_deleted:
            try:
                self._write_recurring_chats_locked(recurring_chats.without_key(key))
            except RecurringChatsError as e:
                _loguru_logger.error("Recurring chat {}: the entry of a deleted chat could not be removed: {}", key, e)
                return UndoneReplacementClose(held_sends=held, is_closed=False)
            return UndoneReplacementClose(held_sends=held, is_closed=True)
        finished = (
            FinishedRecurrenceRequest(request_id=undo.request_id, answer=undo.failure)
            if undo.failure is not None
            else None
        )
        try:
            self._write_recurring_chats_locked(
                recurring_chats.with_entry(key, entry_of_replacement_undone(entry, finished))
            )
        except RecurringChatsError as e:
            _loguru_logger.error(
                "Recurring chat {}: the call was undone, but the file could not be cleared: {}", key, e
            )
            return UndoneReplacementClose(held_sends=held, is_closed=False)
        return UndoneReplacementClose(held_sends=held, is_closed=True)

    def _end_recurrence_call(self, key: RecurringChatKey, ending: UnstartedRecurrenceEnding) -> None:
        with self._lock:
            running = self._recurrence_calls_by_key.pop(key)
        _end_unstarted_recurrence_call(running, ending)

    def _leave_recurrence_undo_stuck(
        self, key: RecurringChatKey, undo: RecurrenceUndo, ending: UnstartedRecurrenceEnding
    ) -> None:
        """End a call whose undo failed for its callers, and let go of it. The key's entry and the record stay as
        the call wrote them, so the chat stays converging, and the settle finishes the undo; the call in flight
        takes the failure the call is answered with, so that the settle keeps that failure for a repeat."""
        with self._lock:
            running = self._recurrence_calls_by_key.pop(key)
            if undo.failure is not None:
                self._write_failure_into_call_locked(key, undo.handoff_id, undo.failure)
        _end_unstarted_recurrence_call(running, ending)

    def _write_failure_into_call_locked(
        self, key: RecurringChatKey, handoff_id: str, failure: FailedRecurrenceAnswer
    ) -> None:
        """Write the failure of a call whose undo is stuck into the key's call in flight, the one of ``handoff_id``.
        A write that fails is logged, and the failure is then not remembered: a repeat of the request is settled as
        a call cut short is. Lock held."""
        recurring_chats = self._recurring_chats_locked()
        entry = recurring_chats.chats.get(key)
        if entry is None or entry.in_flight is None or entry.in_flight.handoff_id != handoff_id:
            return
        in_flight = entry.in_flight.model_copy_update(to_update(entry.in_flight.field_ref().failure, failure))
        try:
            self._write_recurring_chats_locked(
                recurring_chats.with_entry(key, entry_with_call_in_flight(entry, in_flight))
            )
        except RecurringChatsError as e:
            _loguru_logger.error(
                "Recurring chat {}: the failure of its call, whose undo is stuck, was not written into the file, so "
                "no answer is kept for it: {}",
                key,
                e,
            )

    def _close_recurrence_call_of_deleted_chat(self, key: RecurringChatKey, ending: UnstartedRecurrenceEnding) -> None:
        """End a call whose chat was deleted under it: the key has no entry, so that its next call creates a chat,
        and no answer is kept."""
        with self._lock:
            try:
                self._write_recurring_chats_locked(self._recurring_chats_locked().without_key(key))
            except RecurringChatsError as e:
                _loguru_logger.error("Recurring chat {}: the entry of a deleted chat could not be removed: {}", key, e)
            running = self._recurrence_calls_by_key.pop(key)
        if not running.answer.done():
            _end_unstarted_recurrence_call(running, ending)

    def _recorded_model_pick(self, agent_id: str) -> ModelPick | None:
        """The agent's model on all three axes, as its harness last recorded it, or None when it recorded none.

        The harness records the model as it reports it, which is not always an option's id: the pick names the option
        that id matches, as the model bar shows it, and the id as recorded when it matches none."""
        agent_state = self.get_agent_by_id(agent_id)
        if agent_state is None:
            return None
        identity = read_model_identity(get_model_state_path(agent_state.harness, self._get_agent_state_dir(agent_id)))
        if identity is None:
            return None
        choice = resolve_model_choice(identity, self._model_options_for(agent_state))
        model_id = choice.matched.id if choice.matched is not None else identity.model_id
        return ModelPick(model_id=model_id, effort=choice.identity.effort, fast=choice.identity.fast)

    def _wait_for_sends_to_land(self, agent_id: str) -> None:
        """Wait, bounded, while a send is on its way to the agent, which a stop would cut off."""
        deadline = time.monotonic() + _RECURRENCE_SEND_LANDING_WAIT_SECONDS
        while time.monotonic() < deadline and not self._shutdown_event.is_set():
            with self._lock:
                if not self._is_connecting_locked(agent_id):
                    return
            self._pause(_RECURRENCE_SEND_LANDING_POLL_SECONDS)
        _loguru_logger.warning("A send to agent {} had not landed when its recurrence went on", agent_id)

    def _end_runners_of_chat(self, chat_id: ChatId) -> None:
        """End the chat's ``run_in_background.py`` runners and remove their markers; a manager that reads no
        background tasks has none to end. Raises ``OSError`` when the runners may still run."""
        reader = self._background_tasks
        if reader is None:
            return
        ended = reader.end_runners(chat_id)
        if ended:
            _loguru_logger.info(
                "Chat {}: ended {} background command(s) before its next recurrence", chat_id, len(ended)
            )

    def _deliver_unless_late_answer(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        """The switch capabilities' send, through which every held send is handed over, except that the late answer
        to a request a previous recurrence of the agent's chat left pending is dropped, and counts as delivered."""
        if self.drop_late_answer(self.chat_id_of_agent(agent_info.id), text):
            return SendOutcome.OK
        return self._require_switch_capabilities().deliver(agent_info, text, message_id)

    def _watch_through_switch_capabilities(self, agent_info: AgentInfo) -> TranscriptReader:
        return self._require_switch_capabilities().ensure_watcher(agent_info)

    def _discard_recurring_chat_create(self, chat_id: ChatId) -> bool:
        """Remove what the create of a key's first chat left: its agent, tracked or half made, its provisional chat
        if one is left, and the folder the create wrote the chat's settings into.

        False when mngr refused to destroy an agent it lists: the agent lives on, and nothing of the chat is
        removed. A refusal for an agent mngr never listed is how it answers when the create left nothing.
        """
        agent_id = str(chat_id)
        with self._lock:
            is_tracked = agent_id in self._agents
        if is_tracked:
            try:
                self.destroy_agent_process(agent_id)
            except AgentDestroyError as e:
                _loguru_logger.error(
                    "Chat {}: the agent of a recurring chat that did not start could not be destroyed: {}", chat_id, e
                )
                return False
            self.remove_agent(agent_id)
        else:
            self._destroy_half_made_agent(chat_id, agent_id)
        self.discard_provisional_chat(chat_id)
        with self._lock:
            # A chat discarded while it was still listed as being created waits here for its create to land, and
            # no create runs for this one any more.
            self._abandoned_creates.discard(chat_id)
            try:
                self._delete_record_locked(chat_id)
            except ChatRecordError as e:
                _loguru_logger.warning(
                    "Chat {}: could not remove the folder of the chat that was not made: {}", chat_id, e
                )
        return True

    def _close_undone_first_recurrence_call(self, key: RecurringChatKey, ending: UnstartedRecurrenceEnding) -> None:
        _end_unstarted_recurrence_call(self._drop_first_recurrence_call(key), ending)

    def _drop_first_recurrence_call(self, key: RecurringChatKey) -> _RunningRecurrenceCall:
        """Remove the entry of a key whose first call made no chat, and let go of the call, which is returned for
        its callers to be told.

        An entry that cannot be removed stays in flight, for the key's next call or the next start to settle; the
        call's own callers are told all the same.
        """
        with self._lock:
            self._remove_first_call_entry_locked(key)
            return self._recurrence_calls_by_key.pop(key)

    def _remove_first_call_entry(self, key: RecurringChatKey) -> None:
        with self._lock:
            self._remove_first_call_entry_locked(key)

    def _remove_first_call_entry_locked(self, key: RecurringChatKey) -> None:
        """Remove the entry of a key whose first call made no chat; one that cannot be removed stays in flight, for
        the key's next call or the next start to settle. Lock held."""
        try:
            self._write_recurring_chats_locked(self._recurring_chats_locked().without_key(key))
        except RecurringChatsError as e:
            _loguru_logger.error(
                "Recurring chat {}: the entry of a call that made no chat could not be removed: {}", key, e
            )

    def new_recurrence(self, key: RecurringChatKey, call: RecurrenceCall) -> RecurrenceAnswer:
        """Start the next recurrence of the key's chat; a key with no chat takes up the chat the call names, or
        else gets a new one, on its recurrence 1.

        The key's entry is written with the call in flight before anything is created, so that a restart in the
        middle of the call finds what to finish or undo. A refusal comes before that write, and touches nothing.

        Raises ``InvalidRecurrenceRequestError`` for a recipe that restates a label the chat app sets itself, or
        whose title no agent can be named after; ``RecurrenceInterruptedError`` when the chat app's stop cut the call
        short, or came before it; and ``RecurrenceNotReadyError``, before anything is touched, when this process does
        not track the agent the key's chat runs on, which mngr lists.
        """
        owned_keys = sorted(APP_OWNED_LABEL_KEYS.intersection(call.recipe.labels))
        if owned_keys:
            raise InvalidRecurrenceRequestError(
                f"The chat app sets {', '.join(owned_keys)} itself; a recipe cannot restate them"
            )
        if not canonical_agent_name(call.recipe.title):
            raise InvalidRecurrenceRequestError(
                f"The recipe's title {call.recipe.title!r} contains no usable characters to name a chat by"
            )
        if self._shutdown_event.is_set():
            raise RecurrenceInterruptedError("The chat app is stopping and takes no recurrence call")
        answer_of_settle = self._settle_what_the_keys_last_call_left(key, call)
        if answer_of_settle is not None:
            return answer_of_settle
        looked = self._look_at_untracked_chat(key)
        if isinstance(looked, RecurrenceRefused):
            return looked
        answer_to_repeat = (
            repeat_of_a_gone_chats_last_request(key, looked, call.request_id)
            if isinstance(looked, RecurringChatEntry)
            else None
        )
        if answer_to_repeat is not None:
            return answer_to_repeat
        sight = looked if isinstance(looked, ActiveAgentSight) else None
        with self._lock:
            active_agent = self._agent_the_call_replaces_locked(key, call)
        # Resolved before the lock is taken, as every create and every switch resolves its account.
        replacement_account = self._replacement_account(call, active_agent) if active_agent is not None else None
        account_refusal = self._first_recurrence_account_refusal(call) if active_agent is None else None
        with self._lock:
            # A settle claimed since the call's check for one answers no caller, so a repeat must not join it: the
            # call starts over, and that check decides whether it waits for the settle or is refused.
            admission = (
                None
                if key in self._recurrence_settles_by_key
                else self._admit_recurrence_call_locked(
                    key, call, account_refusal, active_agent, replacement_account, sight
                )
            )
        if admission is None:
            return self.new_recurrence(key, call)
        if admission.replacement is not None:
            self._broadcast_chats_updated()
            self._start_replacement(admission.replacement, admission.answer)
        if admission.chat_id_to_create is not None:
            try:
                self._creation_cg.start_new_thread(
                    target=self._recurrence_runner().create_recurring_chat,
                    args=(key, call, admission.chat_id_to_create),
                    name=f"recurrence-{str(admission.chat_id_to_create)[:14]}",
                    is_checked=False,
                    on_failure=lambda error: self._abandon_recurrence_call(key, admission.answer, error),
                )
            except ConcurrencyGroupError as e:
                # Nothing ran for the call, so nothing is left to undo but its entry.
                _loguru_logger.warning("Recurring chat {}: the call's thread could not be started: {}", key, e)
                self._close_undone_first_recurrence_call(
                    key, RecurrenceInterruptedError("The chat app is stopping and could not start the recurrence")
                )
        return admission.answer.result()

    def _start_replacement(self, replacement: RecurrenceReplacement, answer: Future[RecurrenceAnswer]) -> None:
        """Run a call that replaces its chat's agent on a thread of the creation group, as a handoff runs."""
        key = replacement.key
        try:
            self._creation_cg.start_new_thread(
                target=self._run_replacement,
                args=(replacement, answer),
                name=f"recurrence-{str(replacement.chat_id)[:14]}",
                is_checked=False,
                on_failure=lambda error: self._abandon_recurrence_call(key, answer, error),
            )
        except ConcurrencyGroupError as e:
            # Nothing ran for the call, so nothing is left to undo but what it wrote.
            _loguru_logger.warning("Recurring chat {}: the call's thread could not be started: {}", key, e)
            undo = RecurrenceUndo(
                chat_id=replacement.chat_id,
                handoff_id=replacement.handoff.handoff_id,
                request_id=replacement.request_id,
                previous_agent_id=replacement.retiring.agent_id,
                chat_name=replacement.handoff.chat_name,
                failure=None,
                next_agent_id=None,
                is_renamed_aside=False,
            )
            ending = RecurrenceInterruptedError("The chat app is stopping and could not start the recurrence")
            self._close_undone_replacement(key, undo)
            self._end_recurrence_call(key, ending)

    def _run_replacement(self, replacement: RecurrenceReplacement, answer: Future[RecurrenceAnswer]) -> None:
        """Run a call that replaces its chat's agent, then let go of its key: the call holds the key until its work
        after the commit has returned, although it answers at the commit. As the key's owner, it then archives the
        agents its chat ended that a commit could not archive, so that no other call renames them beside it, and no
        answer waits on their archival. A call that ended without a commit let go of the key at its ending, and
        archives nothing."""
        self._recurrence_runner().replace_chat_agent(replacement)
        with self._lock:
            running = self._recurrence_calls_by_key.get(replacement.key)
            is_key_held = running is not None and running.answer is answer
        if is_key_held:
            self._archive_ended_agents_of_key(replacement.key)
        self._let_go_of_recurrence_call(replacement.key, answer)

    def _let_go_of_recurrence_call(self, key: RecurringChatKey, answer: Future[RecurrenceAnswer]) -> None:
        """Let go of the key when the call registered under it is the one that answers through ``answer``, and of
        nothing else: a call whose ending let go of it already may since have been followed by another."""
        with self._lock:
            running = self._recurrence_calls_by_key.get(key)
            if running is not None and running.answer is answer:
                del self._recurrence_calls_by_key[key]

    def _settle_what_the_keys_last_call_left(
        self, key: RecurringChatKey, call: RecurrenceCall
    ) -> RecurrenceRefused | RecurrenceStarted | None:
        """Before a call is taken in, settle the call the key's entry has in flight that no call of this process
        runs: an earlier process's, or one this process could not finish, whose undo, commit or archival was left for
        the settle. The pointer file, the record and mngr are all a settle reads, so it ends the call the same way
        whichever process runs it.

        A settle holds its key, and runs on a thread of its own, whoever claimed it. While one runs, a repeat of the
        call it settles waits for it, and is answered at the settle's commit, or gets what the settle stored; any
        other call is refused ``converging``, unless it claimed the settle itself, when it waits for the settle to
        let go of the key. The commit's ``started`` for a repeat, the refusal of the call too when the settle could
        not finish (``unavailable`` while the chat's record cannot be read, else ``converging``), else None."""
        running, claimed = self._running_settle_or_claim(key)
        while running is not None:
            if running.in_flight.request_id != call.request_id:
                return RecurrenceRefused(
                    reason=RecurrenceRefusalReason.CONVERGING,
                    detail=f"The call left in flight for the recurring chat {key} is being settled",
                )
            started = self._commit_answer_of_settle(running)
            if started is not None:
                return started
            running, claimed = self._running_settle_or_claim(key)
        if claimed is None:
            return None
        self._start_settles((claimed,))
        if claimed.in_flight.request_id == call.request_id:
            started = self._commit_answer_of_settle(claimed)
            if started is not None:
                return started
        refusal = claimed.done.result()
        if not self._is_still_in_flight(claimed):
            return None
        if refusal is not None:
            return refusal
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.CONVERGING,
            detail=f"The call left in flight for the recurring chat {key} could not be settled yet",
        )

    def _commit_answer_of_settle(self, settle: _RecurrenceSettle) -> RecurrenceStarted | None:
        """Wait until the settle answers its call at a commit that closed the key's entry, or lets go of the key: that
        commit's ``started``, or None once the settle has let go without one. A commit whose close could not be
        written leaves the call in flight, so a repeat gets no answer from it."""
        wait((settle.running.answer, settle.done), return_when=FIRST_COMPLETED)
        answer = settle.running.answer
        if answer.done() and answer.exception() is None:
            started = answer.result()
            if isinstance(started, RecurrenceStarted) and not self._is_still_in_flight(settle):
                return started
        settle.done.result()
        return None

    def _is_still_in_flight(self, settle: _RecurrenceSettle) -> bool:
        """Whether the key's entry still has in flight the call the settle settles, by the pointer file."""
        with self._lock:
            entry = self._keyed_chats_locked().chats.get(settle.key)
            return entry is not None and entry.in_flight == settle.in_flight

    def _archive_ended_agents_of_key(self, key: RecurringChatKey) -> None:
        """Archive every agent of the key's chat that its record lists as ended and that mngr still lists without its
        archival name and labels: what a commit that could not archive its previous agent left, read here and never
        kept. Only what holds the key calls it. A failure is logged, and stops nothing. A secondary chat app archives
        nothing. Lock not held."""
        with self._lock:
            entry = self._keyed_chats_locked().chats.get(key)
            record = self._chat_record_by_id.get(entry.chat_id) if entry is not None else None
            if self._is_secondary or record is None:
                return
            unarchived = _ended_agents_left_unarchived(record, self._agents)
        for ended, archival_name, chat_title in unarchived:
            self._recurrence_runner().archive_ended_agent(record.chat_id, ended, archival_name, chat_title)

    def _claim_keys_owing_archivals_locked(self) -> tuple[tuple[RecurringChatKey, _RunningRecurrenceCall], ...]:
        """Claim, for the start's archival, every key with no call in flight whose chat owes archivals, once mngr's
        agents have been read; a key with a call in flight is its settle's. A secondary chat app claims nothing. Lock
        held."""
        if self._is_secondary or not self._is_agent_list_known:
            return ()
        claimed: list[tuple[RecurringChatKey, _RunningRecurrenceCall]] = []
        for key, entry in self._keyed_chats_locked().chats.items():
            record = self._chat_record_by_id.get(entry.chat_id)
            if (
                entry.in_flight is not None
                or key in self._recurrence_calls_by_key
                or record is None
                or not _ended_agents_left_unarchived(record, self._agents)
            ):
                continue
            running = _RunningRecurrenceCall(request_id=None, answer=Future())
            self._recurrence_calls_by_key[key] = running
            claimed.append((key, running))
        return tuple(claimed)

    def _start_archivals(self, claims: Sequence[tuple[RecurringChatKey, _RunningRecurrenceCall]]) -> None:
        """Archive what each claimed key's chat owes on a thread of its own, then let go of the key."""
        for key, running in claims:
            try:
                self._creation_cg.start_new_thread(
                    target=self._archive_ended_agents_of_claimed_key,
                    args=(key, running.answer),
                    name=f"recurrence-archival-{key[:20]}",
                    is_checked=False,
                )
            except ConcurrencyGroupError as e:
                _loguru_logger.warning("Recurring chat {}: its ended agents were not archived at start: {}", key, e)
                self._let_go_of_recurrence_call(key, running.answer)

    def _archive_ended_agents_of_claimed_key(self, key: RecurringChatKey, answer: Future[RecurrenceAnswer]) -> None:
        try:
            self._archive_ended_agents_of_key(key)
        finally:
            self._let_go_of_recurrence_call(key, answer)

    def _running_settle_or_claim(
        self, key: RecurringChatKey
    ) -> tuple[_RecurrenceSettle | None, _RecurrenceSettle | None]:
        """The key's settle already running, or else the settle this claims for the key's call left in flight, if
        any, in one hold of the lock."""
        with self._lock:
            running = self._recurrence_settles_by_key.get(key)
            return running, self._claim_call_left_in_flight_locked(key) if running is None else None

    def _claim_calls_left_in_flight_locked(self) -> tuple[_RecurrenceSettle, ...]:
        """Claim every key's call in flight that no call of this process runs, for a settle each. Lock held."""
        claimed = (self._claim_call_left_in_flight_locked(key) for key in self._keyed_chats_locked().chats)
        return tuple(settle for settle in claimed if settle is not None)

    def _claim_call_left_in_flight_locked(self, key: RecurringChatKey) -> _RecurrenceSettle | None:
        """Claim the key's call in flight for a settle, when no call of this process runs it, and only once mngr's
        agents have been read: an empty listing would read every next agent as absent. A secondary chat app settles
        nothing. Lock held."""
        if self._is_secondary or self._handoff_capabilities is None or not self._is_agent_list_known:
            return None
        entry = self._keyed_chats_locked().chats.get(key)
        if (
            entry is None
            or entry.in_flight is None
            or key in self._recurrence_calls_by_key
            or key in self._recurrence_settles_by_key
        ):
            return None
        running = _RunningRecurrenceCall(request_id=entry.in_flight.request_id, answer=Future())
        settle = _RecurrenceSettle(key=key, in_flight=entry.in_flight, running=running, done=Future())
        self._recurrence_settles_by_key[key] = settle
        self._recurrence_calls_by_key[key] = running
        return settle

    def _start_settles(self, settles: Sequence[_RecurrenceSettle]) -> None:
        """Settle each claimed call on a thread of its own, as a handoff resumes."""
        for settle in settles:
            try:
                self._creation_cg.start_new_thread(
                    target=self._settle_call_left_in_flight,
                    args=(settle,),
                    name=f"recurrence-settle-{settle.key[:20]}",
                    is_checked=False,
                )
            except ConcurrencyGroupError as e:
                _loguru_logger.warning("Recurring chat {}: its call left in flight was not settled: {}", settle.key, e)
                self._let_go_of_settle(settle, None)

    def _settle_call_left_in_flight(self, settle: _RecurrenceSettle) -> None:
        """Settle a call in flight that no call of this process runs, archive what the key's chat owes, as the key's
        owner, then let go of its key."""
        refusal: RecurrenceRefused | None = None
        try:
            refusal = self._settle_claimed_call(settle)
            self._archive_ended_agents_of_key(settle.key)
        finally:
            self._let_go_of_settle(settle, refusal)

    def _let_go_of_settle(self, settle: _RecurrenceSettle, refusal: RecurrenceRefused | None) -> None:
        with self._lock:
            self._recurrence_settles_by_key.pop(settle.key, None)
            if self._recurrence_calls_by_key.get(settle.key) is settle.running:
                del self._recurrence_calls_by_key[settle.key]
        settle.done.set_result(refusal)

    def _settle_claimed_call(self, settle: _RecurrenceSettle) -> RecurrenceRefused | None:
        """Settle the claimed call as ``settlement_of_call_left_in_flight`` decides from what is found; the refusal
        ``unavailable`` when the chat's record cannot be read, which leaves the call in flight, since a record that
        cannot be read is not a deleted chat."""
        try:
            read = self._read_call_left_in_flight(settle)
        except ChatRecordError as e:
            _loguru_logger.warning(
                "Recurring chat {}: its call left in flight waits for its chat's record: {}", settle.key, e
            )
            return RecurrenceRefused(
                reason=RecurrenceRefusalReason.UNAVAILABLE,
                detail=f"The record of the recurring chat {settle.key}'s chat cannot be read: {e}",
            )
        except (HandoffError, OSError) as e:
            _loguru_logger.warning("Recurring chat {}: its call left in flight cannot be read yet: {}", settle.key, e)
            return None
        if read is None:
            return None
        match settlement_of_call_left_in_flight(read.findings):
            case LeftInFlightSettlement.CLEAR_CALL:
                self._clear_call_left_in_flight(settle)
            case LeftInFlightSettlement.UNDO:
                self._undo_call_left_in_flight(settle, read)
            case LeftInFlightSettlement.COMMIT:
                self._commit_call_left_in_flight(settle, read)
            case LeftInFlightSettlement.DISCARD_CHAT:
                self._discard_first_call_left_in_flight(settle, read)
            case LeftInFlightSettlement.START_FIRST_RECURRENCE:
                self._start_first_recurrence_left_in_flight(settle, read)
            case LeftInFlightSettlement.DROP_KEY:
                self._drop_key_of_call_left_in_flight(settle)
            case _ as unreachable:
                assert_never(unreachable)
        return None

    def _read_call_left_in_flight(self, settle: _RecurrenceSettle) -> _CallLeftInFlightRead | None:
        """What the record and mngr show of the call; None when the key's entry no longer names it. A record of the
        chat that this process could not read before is read again, and taken in when it now reads. Raises
        ``ChatRecordError`` when the chat's record cannot be read, and ``HandoffError`` or ``OSError`` when the next
        agent's transcript cannot be read."""
        in_flight = settle.in_flight
        with self._lock:
            entry = self._recurring_chats_locked().chats.get(settle.key)
            if entry is None or entry.in_flight != in_flight:
                return None
            record = self._chat_record_by_id.get(entry.chat_id)
            recorded_handoff = (
                record.handoff
                if record is not None
                and record.handoff is not None
                and record.handoff.handoff_id == in_flight.handoff_id
                else None
            )
            is_next_agent_on_record = record is not None and record.agents[-1].agent_id == in_flight.next_agent_id
            is_chat_deleted = (
                in_flight.handoff_id is not None and record is None and str(entry.chat_id) not in self._agents
            )
            handoff = (
                self._replacement_of_committed_call_locked(in_flight, record)
                if recorded_handoff is None and record is not None and is_next_agent_on_record
                else recorded_handoff
            )
            previous = (
                next((agent for agent in record.agents if agent.seq == handoff.retiring_seq), None)
                if record is not None and handoff is not None
                else None
            )
            previous_state = self._agents.get(previous.agent_id) if previous is not None else None
        if record is None and in_flight.handoff_id is not None and self._take_in_record_on_disk(entry.chat_id):
            return self._read_call_left_in_flight(settle)
        next_agent, opening_taken_at = self._read_next_agent(in_flight.next_agent_id, in_flight.opening_message)
        is_previous_agent_archived = (
            previous is not None
            and handoff is not None
            and previous_state is not None
            and previous_state.name == archival_name_of(previous, handoff.chat_name)
        )
        return _CallLeftInFlightRead(
            findings=LeftInFlightFindings(
                is_chat_being_created=in_flight.handoff_id is None,
                is_call_on_record=recorded_handoff is not None,
                is_next_agent_on_record=is_next_agent_on_record,
                next_agent=next_agent,
                is_previous_agent_archived=is_previous_agent_archived,
                is_answered_failed=in_flight.failure is not None,
                is_chat_deleted=is_chat_deleted,
            ),
            chat_id=entry.chat_id,
            recurrence=entry.recurrence,
            handoff=handoff,
            previous=previous,
            previous_name=previous_state.name if previous_state is not None else None,
            opening_taken_at=opening_taken_at,
        )

    def _take_in_record_on_disk(self, chat_id: ChatId) -> bool:
        """Take in the chat's record from the store, which this process could not read before: False when the chat
        has no record at all. Raises ``ChatRecordError`` while the record still cannot be read."""
        record = self._chat_record_store.read(chat_id)
        if record is None:
            return False
        with self._lock:
            self._chat_record_by_id.setdefault(chat_id, record)
            self._records_changed.notify_all()
        self._broadcast_chats_updated()
        return True

    def _replacement_of_committed_call_locked(
        self, in_flight: RecurrenceCallInFlight, record: ChatRecord
    ) -> ChatHandoffRecord | None:
        """The replacement of a call whose record lists its next agent and carries the replacement no more, rebuilt;
        None when mngr no longer lists the next agent, whose names it needs. Lock held."""
        successor = record.agents[-1]
        retiring = next((agent for agent in record.agents if agent.seq == successor.seq - 1), None)
        successor_state = self._agents.get(successor.agent_id)
        if in_flight.handoff_id is None or retiring is None or successor_state is None:
            return None
        return replacement_of_committed_call(
            handoff_id=in_flight.handoff_id,
            request_id=in_flight.request_id,
            retiring=retiring,
            successor=successor,
            chat_name=successor_state.name,
            chat_title=successor_state.labels.get("display_name") or successor_state.name,
            project_label=successor_state.labels.get("project", ""),
        )

    def _read_next_agent(self, agent_id: str, opening_message: str) -> tuple[NextAgentFinding, datetime | None]:
        """Whether mngr lists the agent, and whether its transcript shows it took the opening message; with that, when
        it took it."""
        agent_info = self.get_agent_info_by_id(agent_id)
        if agent_info is None:
            return NextAgentFinding.ABSENT, None
        events = self._watch_through_switch_capabilities(agent_info).get_all_events()
        taken_at = opening_taken_at(events, opening_message, datetime.now(timezone.utc))
        if taken_at is None:
            return NextAgentFinding.WITHOUT_TURN, None
        return NextAgentFinding.WITH_TURN, taken_at

    def _start_first_recurrence_left_in_flight(self, settle: _RecurrenceSettle, read: _CallLeftInFlightRead) -> bool:
        """Close a key's first call whose agent took its opening message as recurrence 1, stamping the chat as
        messaged, keeping ``started`` for a repeat and asking for the chat's window, as the call's own close does."""
        self.record_message_sent(read.chat_id)
        self._close_started_recurrence(
            settle.key,
            settle.in_flight.request_id,
            read.chat_id,
            read.opening_taken_at if read.opening_taken_at is not None else datetime.now(timezone.utc),
        )
        with self._lock:
            entry = self._recurring_chats_locked().chats.get(settle.key)
            return entry is None or entry.in_flight is None

    def _discard_first_call_left_in_flight(self, settle: _RecurrenceSettle, read: _CallLeftInFlightRead) -> bool:
        """Remove what a key's first call that made no chat left: its agent, which may be half made, the chat's
        folder, and the key's entry, keeping no answer."""
        if not self._discard_recurring_chat_create(read.chat_id):
            return False
        self._drop_first_recurrence_call(settle.key)
        with self._lock:
            return settle.key not in self._recurring_chats_locked().chats

    def _commit_call_left_in_flight(self, settle: _RecurrenceSettle, read: _CallLeftInFlightRead) -> bool:
        """Commit a call whose recurrence started before the restart. A record that lists a next agent mngr no longer
        lists gives no replacement to commit through, whose steps need that agent's names: the commit then stands as
        the record has it."""
        handoff = read.handoff
        previous = read.previous
        if handoff is None or previous is None:
            return self._finish_file_of_commit_on_record(settle)
        in_flight = settle.in_flight
        replacement = RecurrenceReplacement(
            key=settle.key,
            request_id=in_flight.request_id,
            opening_message=in_flight.opening_message,
            recipe=in_flight.recipe,
            chat_id=read.chat_id,
            handoff=handoff,
            retiring=previous,
            recurrence=read.recurrence + 1,
            is_busy_replaced=in_flight.is_busy_replaced,
            is_previous_agent_renamed_aside=read.previous_name == swap_name(handoff.handoff_id),
        )
        self._recurrence_runner().commit(
            replacement, read.opening_taken_at if read.opening_taken_at is not None else datetime.now(timezone.utc)
        )
        with self._lock:
            entry = self._keyed_chats_locked().chats.get(settle.key)
            return entry is None or entry.in_flight is None

    def _finish_file_of_commit_on_record(self, settle: _RecurrenceSettle) -> bool:
        """Finish the pointer file's part of a commit whose record lists its next agent: the key's entry moves on to
        the recurrence the record began, keeping ``started`` for a repeat, and the commit asks for the chat's window.
        No agent is touched. False when the record does not list the next agent, or the file cannot be written."""
        in_flight = settle.in_flight
        with self._lock:
            entry = self._recurring_chats_locked().chats.get(settle.key)
            record = self._chat_record_by_id.get(entry.chat_id) if entry is not None else None
        if entry is None or entry.in_flight != in_flight:
            return True
        next_entry = record.agents[-1] if record is not None else None
        if next_entry is None or next_entry.agent_id != in_flight.next_agent_id:
            _loguru_logger.error(
                "Recurring chat {}: its record carries no replacement to commit and does not list the next agent",
                settle.key,
            )
            return False
        answer = replacement_started_answer(
            next_entry.agent_id,
            entry.recurrence + 1,
            self.opening_event_id_of_switch(entry.chat_id, next_entry.seq - 1),
            in_flight.is_busy_replaced,
        )
        with self._lock:
            recurring_chats = self._recurring_chats_locked()
            entry = recurring_chats.chats.get(settle.key)
            if entry is None or entry.in_flight != in_flight:
                return True
            closed = entry_of_recurrence_started(
                entry, in_flight.request_id, answer, next_entry.started_at, in_flight.abandoned_requests
            )
            try:
                self._write_recurring_chats_locked(recurring_chats.with_entry(settle.key, closed))
            except RecurringChatsError as e:
                _loguru_logger.error("Recurring chat {}: the commit's file could not be closed: {}", settle.key, e)
                return False
        _loguru_logger.info(
            "Recurring chat {}: recurrence {}, on agent {}, stands as its record has it",
            settle.key,
            answer.recurrence,
            next_entry.agent_id,
        )
        self._request_recurrence_window(entry.chat_id)
        return True

    def _undo_call_left_in_flight(self, settle: _RecurrenceSettle, read: _CallLeftInFlightRead) -> bool:
        """Undo a call the restart cut short, keeping no answer for it unless it was answered ``failed`` before the
        restart, with its undo stuck, which keeps that failure.

        The next agent is destroyed by its id whether or not the chat app's view holds it: a create that failed may
        have made it all the same, and mngr destroys nothing, and says so, under an id it does not know."""
        handoff = read.handoff
        previous = read.previous
        assert handoff is not None and previous is not None, "an undo is chosen only for a call on the record"
        undo = RecurrenceUndo(
            chat_id=read.chat_id,
            handoff_id=handoff.handoff_id,
            request_id=settle.in_flight.request_id,
            previous_agent_id=previous.agent_id,
            chat_name=handoff.chat_name,
            failure=settle.in_flight.failure,
            next_agent_id=settle.in_flight.next_agent_id,
            is_renamed_aside=read.previous_name == swap_name(handoff.handoff_id),
        )
        return self._recurrence_runner().retry_undo(settle.key, undo)

    def _drop_key_of_call_left_in_flight(self, settle: _RecurrenceSettle) -> bool:
        """End a call whose chat was deleted under it: destroy its next agent by its id, whether or not the chat app's
        view holds it, as the settle's undo does, and remove the key's entry, keeping no answer, so that the key's
        next call creates a chat. False when the agent cannot be destroyed or the file cannot be written, which leaves
        the call in flight."""
        next_agent_id = settle.in_flight.next_agent_id
        try:
            self.destroy_agent_process(next_agent_id)
        except AgentDestroyError as e:
            _loguru_logger.error(
                "Recurring chat {}: the next agent {} of its deleted chat could not be destroyed: {}",
                settle.key,
                next_agent_id,
                e,
            )
            return False
        self.remove_agent(next_agent_id)
        with self._lock:
            recurring_chats = self._recurring_chats_locked()
            entry = recurring_chats.chats.get(settle.key)
            if entry is None or entry.in_flight != settle.in_flight:
                return True
            try:
                self._write_recurring_chats_locked(recurring_chats.without_key(settle.key))
            except RecurringChatsError as e:
                _loguru_logger.error(
                    "Recurring chat {}: the entry of its deleted chat could not be removed: {}", settle.key, e
                )
                return False
        return True

    def _clear_call_left_in_flight(self, settle: _RecurrenceSettle) -> bool:
        """Clear a call that only the key's entry names, keeping no answer for it, since the restart undid it, unless
        it was answered ``failed`` before the restart, with its undo stuck, which keeps that failure."""
        failure = settle.in_flight.failure
        finished = (
            FinishedRecurrenceRequest(request_id=settle.in_flight.request_id, answer=failure)
            if failure is not None
            else None
        )
        with self._lock:
            recurring_chats = self._recurring_chats_locked()
            entry = recurring_chats.chats.get(settle.key)
            if entry is None or entry.in_flight != settle.in_flight:
                return True
            try:
                self._write_recurring_chats_locked(
                    recurring_chats.with_entry(settle.key, entry_of_replacement_undone(entry, finished))
                )
            except RecurringChatsError as e:
                _loguru_logger.error(
                    "Recurring chat {}: its call left in flight could not be cleared: {}", settle.key, e
                )
                return False
        return True

    def _agent_the_call_replaces_locked(self, key: RecurringChatKey, call: RecurrenceCall) -> AgentStateItem | None:
        """The tracked agent the key's chat runs on, or for a key with no chat the one the chat the call names to take
        up runs on; None when there is none this process can read. Lock held."""
        entry = self._keyed_chats_locked().chats.get(key)
        chat_id = entry.chat_id if entry is not None else call.adopt_chat_id
        chat = self._resolve_chat_locked(chat_id) if chat_id is not None else None
        return self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None

    def _replacement_account(self, call: RecurrenceCall, active_agent: AgentStateItem) -> Account | RecurrenceRefused:
        """The account a call's next agent runs on: the one the call names, which must be signed in on a lane this
        build has; else the chat's own, which must still be signed in; else, for an agent that names none, the account
        a new chat would take."""
        own_account_id = account_id_of(active_agent.harness, active_agent.labels)
        try:
            account = resolve_binding(call.account or own_account_id or "")
        except NoAccountsError as e:
            reason = (
                RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE
                if call.account
                else RecurrenceRefusalReason.SIGNED_OUT
                if own_account_id
                else RecurrenceRefusalReason.NO_ACCOUNT
            )
            return RecurrenceRefused(reason=reason, detail=str(e))
        except (AccountError, BindingError) as e:
            reason = (
                RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE
                if call.account or not own_account_id
                else RecurrenceRefusalReason.SIGNED_OUT
            )
            return RecurrenceRefused(reason=reason, detail=str(e))
        return account

    def _abandon_recurrence_call(
        self, key: RecurringChatKey, answer: Future[RecurrenceAnswer], error: BaseException
    ) -> None:
        """Let go of the key for a call whose thread ended on an error, and give its callers that error unless they
        were answered already, rather than leave them waiting. Only the call's own hold on the key is let go, so a
        call or a settle registered under the key since is left alone.

        What the call left behind is not known, so the key's entry stays as the call left it, for the key's next call
        or the next start to settle.
        """
        self._let_go_of_recurrence_call(key, answer)
        if not answer.done():
            answer.set_exception(error)

    def _admit_recurrence_call_locked(
        self,
        key: RecurringChatKey,
        call: RecurrenceCall,
        account_refusal: RecurrenceRefused | None,
        resolved_for: AgentStateItem | None,
        replacement_account: Account | RecurrenceRefused | None,
        sight: ActiveAgentSight | None,
    ) -> _RecurrenceAdmission:
        """Take one call of ``new_recurrence`` in, in one hold of the lock: answer it at once, join it to the call
        of the same request already running, or write its entry and register it as the key's running call.
        ``sight`` is what a fresh listing showed of the agent the key's chat runs on, when this process tracks none
        and the chat is not gone: listed, so that a repeat of a ``started`` call gets the names it was kept with."""
        if self._is_secondary:
            return _answered_at_once(
                RecurrenceRefused(
                    reason=RecurrenceRefusalReason.UNAVAILABLE,
                    detail="A preview of the chat app starts no recurrence; call the live chat app",
                )
            )
        try:
            recurring_chats = self._recurring_chats_locked()
        except RecurringChatsError as e:
            return _answered_at_once(RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(e)))
        running = self._recurrence_calls_by_key.get(key)
        if running is not None and running.request_id == call.request_id:
            return _RecurrenceAdmission(answer=running.answer, chat_id_to_create=None)
        entry = recurring_chats.chats.get(key)
        # A call in flight that no call of this process runs is an earlier process's: until it is settled, whether
        # its chat was made is not known, so not even a repeat of it may go ahead.
        if running is not None or (entry is not None and entry.in_flight is not None):
            return _answered_at_once(
                RecurrenceRefused(
                    reason=RecurrenceRefusalReason.CONVERGING,
                    detail=f"Another call is in flight for the recurring chat {key}",
                )
            )
        if entry is not None and entry.last_request is not None and entry.last_request.request_id == call.request_id:
            return _answered_at_once(self._stored_recurrence_answer_locked(entry.chat_id, entry.last_request, sight))
        if entry is not None:
            return self._admit_replacement_locked(key, call, recurring_chats, entry, resolved_for, replacement_account)
        if call.adopt_chat_id is not None and not self._names_no_chat_locked(call.adopt_chat_id):
            return self._admit_take_up_locked(
                key, call, recurring_chats, call.adopt_chat_id, resolved_for, replacement_account
            )
        # An agent resolved outside the lock for a key that has no chat now is one gone since, the chat named to take
        # up's or the key's own: the account was resolved for that agent and never checked for a new chat.
        if resolved_for is not None:
            return _answered_at_once(
                RecurrenceRefused(
                    reason=RecurrenceRefusalReason.CONVERGING,
                    detail=f"The chat of agent {resolved_for.id} went away while the call was taken in",
                )
            )
        if account_refusal is not None:
            return _answered_at_once(account_refusal)
        chat_id = ChatId(str(AgentId()))
        try:
            self._write_recurring_chats_locked(
                recurring_chats.with_entry(key, entry_of_first_call_in_flight(call, chat_id))
            )
        except RecurringChatsError as e:
            return _answered_at_once(RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(e)))
        admitted = _RunningRecurrenceCall(request_id=call.request_id, answer=Future())
        self._recurrence_calls_by_key[key] = admitted
        return _RecurrenceAdmission(answer=admitted.answer, chat_id_to_create=chat_id)

    def _admit_take_up_locked(
        self,
        key: RecurringChatKey,
        call: RecurrenceCall,
        recurring_chats: RecurringChatsFile,
        chat_id: ChatId,
        resolved_for: AgentStateItem | None,
        replacement_account: Account | RecurrenceRefused | None,
    ) -> _RecurrenceAdmission:
        """Take in a call that names a chat to take up for a key that has none: refuse a chat that may not be taken
        up, else enter it under the key, on the recurrence its agents carry, and take the call in as one that
        replaces its agent. Lock held."""
        agent = next((agent for agent, chat in self._listed_chats_locked() if chat.chat_id == chat_id), None)
        refusal = take_up_refusal(
            chat_id,
            TakeUpCheck(
                is_listed=agent is not None,
                is_room=agent is not None and agent.harness is HarnessType.ROOM,
                is_main_chat=self._main_chat.read() == chat_id,
                other_key=recurring_chats.key_for_chat(chat_id),
            ),
        )
        if refusal is not None:
            return _answered_at_once(refusal)
        entry = entry_of_chat_taken_up(
            chat_id, self._recurrence_of_chat_taken_up_locked(chat_id), datetime.now(timezone.utc)
        )
        return self._admit_replacement_locked(key, call, recurring_chats, entry, resolved_for, replacement_account)

    def _admit_replacement_locked(
        self,
        key: RecurringChatKey,
        call: RecurrenceCall,
        recurring_chats: RecurringChatsFile,
        entry: RecurringChatEntry,
        resolved_for: AgentStateItem | None,
        replacement_account: Account | RecurrenceRefused | None,
    ) -> _RecurrenceAdmission:
        """Take in a call that replaces its chat's agent: refuse it as ``replacement_refusal`` decides, or write it
        down as in flight, in the pointer file and then in the chat's record, and register it. Raises
        ``RecurrenceNotReadyError`` when this process does not track the chat's active agent. Lock held."""
        chat = self._resolve_chat_locked(entry.chat_id)
        agent = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
        if chat is None or agent is None:
            raise RecurrenceNotReadyError(entry.chat_id)
        transition = chat.transition
        if transition is not None:
            converging_detail: str | None = _converging_detail_of(transition)
        elif chat.chat_id in self._restarts_on_request_by_chat:
            converging_detail = _RESTARTING_ON_REQUEST_DETAIL
        else:
            converging_detail = None
        status = self._chat_status_locked(chat.chat_id, agent)
        harness = harness_for(replacement_account) if isinstance(replacement_account, Account) else None
        # The account was resolved outside the lock; a switch or a rebind that landed since has moved the chat.
        is_resolution_stale = (
            resolved_for is None
            or resolved_for.id != agent.id
            or account_id_of(resolved_for.harness, resolved_for.labels) != account_id_of(agent.harness, agent.labels)
        )
        refusal = replacement_refusal(
            ReplacementCheck(
                is_room=agent.harness is HarnessType.ROOM,
                converging_detail=converging_detail,
                status=status,
                interrupt=call.interrupt,
                account_refusal=None if is_resolution_stale else _account_refusal_of(replacement_account, harness),
            )
        )
        if refusal is not None:
            return _answered_at_once(refusal)
        if is_resolution_stale or not isinstance(replacement_account, Account) or harness is None:
            return _answered_at_once(
                RecurrenceRefused(
                    reason=RecurrenceRefusalReason.CONVERGING,
                    detail=f"The chat of the recurring chat {key} moved to another agent or account while the call "
                    "was taken in",
                )
            )
        account = replacement_account
        now = datetime.now(timezone.utc)
        record = self._chat_record_by_id.get(chat.chat_id)
        record = record if record is not None else self._first_record_locked(chat.chat_id, agent, now)
        names = next_agent_names(
            agent.name, agent.labels.get("display_name") or agent.name, self._taken_names_locked(agent.id)
        )
        handoff = replacement_handoff_record(
            handoff_id=uuid4().hex,
            request_id=call.request_id,
            started_at=now,
            account=account,
            harness=harness,
            retiring=record.agents[-1],
            next_agent_id=str(AgentId()),
            chat_name=names.chat_name,
            chat_title=names.chat_title,
            project_label=agent.labels.get("project", ""),
        )
        is_busy_replaced = is_busy_status(status)
        in_flight = RecurrenceCallInFlight(
            request_id=call.request_id,
            handoff_id=handoff.handoff_id,
            next_agent_id=handoff.next_agent_id,
            recipe=call.recipe,
            opening_message=call.opening_message,
            is_busy_replaced=is_busy_replaced,
        )
        try:
            self._write_recurring_chats_locked(
                recurring_chats.with_entry(key, entry_with_call_in_flight(entry, in_flight))
            )
        except RecurringChatsError as e:
            return _answered_at_once(RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(e)))
        try:
            self._write_record_locked(record.with_converging(handoff))
        except (ChatRecordError, OSError) as e:
            try:
                self._write_recurring_chats_locked(recurring_chats)
            except RecurringChatsError as restore_error:
                _loguru_logger.error(
                    "Recurring chat {}: the call is written down only in the file, for the settle to clear: {}",
                    key,
                    restore_error,
                )
            return _answered_at_once(RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(e)))
        admitted = _RunningRecurrenceCall(request_id=call.request_id, answer=Future())
        self._recurrence_calls_by_key[key] = admitted
        return _RecurrenceAdmission(
            answer=admitted.answer,
            chat_id_to_create=None,
            replacement=RecurrenceReplacement(
                key=key,
                request_id=call.request_id,
                opening_message=call.opening_message,
                recipe=call.recipe,
                chat_id=chat.chat_id,
                handoff=handoff,
                retiring=record.agents[-1],
                recurrence=entry.recurrence + 1,
                is_busy_replaced=is_busy_replaced,
                is_previous_agent_renamed_aside=names.is_previous_agent_renamed_aside,
            ),
        )

    def current_recurrence(self, key: RecurringChatKey) -> CurrentRecurrence | RecurrenceRefused | None:
        """The key's chat and its current recurrence; None until the key's first recurrence has started, and for a
        key whose chat is gone, whose entry is dropped then; refused ``unavailable`` in a secondary chat app, and
        where the pointer file cannot be read or written."""
        looked = self._look_at_untracked_chat(key)
        if isinstance(looked, RecurrenceRefused):
            return looked
        with self._lock:
            refusal = self._recurring_chats_unavailable_locked()
            if refusal is not None:
                return refusal
            entry = self._recurring_chats_locked().chats.get(key)
            if entry is None or entry.recurrence == 0:
                return None
            return CurrentRecurrence(
                chat_id=entry.chat_id,
                recurrence=entry.recurrence,
                recurrence_id=current_recurrence_id(entry.chat_id, self._listed_members_locked(entry.chat_id)),
            )

    def remove_recurring_chat_key(self, key: RecurringChatKey) -> RecurrenceRefused | None:
        """Remove the key, whose chat stays as an ordinary chat; None once the key points at nothing, whether or
        not it pointed at a chat before; refused ``converging`` while a call holds the key, and ``unavailable`` in
        a secondary chat app and where the pointer file cannot be read or written."""
        with self._lock:
            refusal = self._recurring_chats_unavailable_locked()
            if refusal is not None:
                return refusal
            recurring_chats = self._recurring_chats_locked()
            entry = recurring_chats.chats.get(key)
            if self._is_call_on_key_locked(key, entry):
                return RecurrenceRefused(
                    reason=RecurrenceRefusalReason.CONVERGING,
                    detail=f"A call is in flight for the recurring chat {key}",
                )
            if entry is None:
                return None
            try:
                self._write_recurring_chats_locked(recurring_chats.without_key(key))
            except RecurringChatsError as e:
                return RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(e))
        return None

    def _recurring_chats_unavailable_locked(self) -> RecurrenceRefused | None:
        """The refusal of every recurring chats' route in a chat app that may not act on them, or that cannot read
        the pointer file, else None. Lock held."""
        if self._is_secondary:
            return RecurrenceRefused(
                reason=RecurrenceRefusalReason.UNAVAILABLE,
                detail="A preview of the chat app acts on no recurring chat; call the live chat app",
            )
        if isinstance(self._recurring_chats, RecurringChatsError):
            return RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(self._recurring_chats))
        return None

    def _is_call_on_key_locked(self, key: RecurringChatKey, entry: RecurringChatEntry | None) -> bool:
        """Whether a call holds the key: one this process runs or settles, or a call the key's entry has in flight,
        which a settle has yet to finish. Lock held."""
        return key in self._recurrence_calls_by_key or (entry is not None and entry.in_flight is not None)

    def _look_at_untracked_chat(
        self, key: RecurringChatKey
    ) -> RecurringChatEntry | ActiveAgentSight | RecurrenceRefused | None:
        """Look at the key's chat in a fresh listing of mngr's agents when this process does not track the agent it
        runs on, and drop the key's entry when the chat is gone. Returns the entry dropped; else what the listing
        shows of the chat's active agent; None when no listing was made, or the entry changed under it; and the
        refusal ``unavailable`` when the pointer file cannot be written to drop the entry.

        A chat whose active agent the manager does not track may only be one the observe stream has not reported
        yet, and a wrong "gone" cannot be taken back: the next call would create a second chat. So the chat is gone
        only when a fresh listing of mngr's agents does not show its active agent, and never before mngr's agents
        have been read. Other agents of the chat that mngr lists do not keep it: a recurring chat keeps no settings
        of its own, and they live on its active agent. An entry with a call in flight, or one a call of this process
        still holds, is left to that call.
        """
        with self._lock:
            entry = self._entry_of_untracked_chat_locked(key)
            chat = self._resolve_chat_locked(entry.chat_id) if entry is not None else None
            active_agent_id = chat.active_agent_id if chat is not None else None
        if entry is None:
            return None
        try:
            listing = self._agent_lister()
        except (OSError, ValueError, RuntimeError, MngrError) as e:
            _loguru_logger.warning(
                "Recurring chat {}: mngr's agents could not be listed to see if its chat is gone: {}", key, e
            )
            return None
        sight = sight_of_untracked_active_agent(active_agent_id, listing)
        if sight is not ActiveAgentSight.CHAT_GONE:
            return sight
        with self._lock:
            if self._entry_of_untracked_chat_locked(key) != entry:
                return None
            try:
                self._write_recurring_chats_locked(self._recurring_chats_locked().without_key(key))
            except RecurringChatsError as e:
                _loguru_logger.error(
                    "Recurring chat {}: the entry of its chat, which is gone, could not be dropped: {}", key, e
                )
                return RecurrenceRefused(reason=RecurrenceRefusalReason.UNAVAILABLE, detail=str(e))
        _loguru_logger.info(
            "Recurring chat {}: mngr does not list the agent its chat {} runs on, so the key points at nothing now",
            key,
            entry.chat_id,
        )
        return entry

    def _entry_of_untracked_chat_locked(self, key: RecurringChatKey) -> RecurringChatEntry | None:
        """The key's entry when its chat's active agent is not one the manager tracks, with no call on the key, in a
        live chat app that has read mngr's agents; else None. Lock held."""
        if self._is_secondary or not self._is_agent_list_known:
            return None
        entry = self._keyed_chats_locked().chats.get(key)
        if entry is None or self._is_call_on_key_locked(key, entry):
            return None
        chat = self._resolve_chat_locked(entry.chat_id)
        if chat is not None and chat.active_agent_id in self._agents:
            return None
        return entry

    def _listed_members_locked(self, chat_id: ChatId) -> list[AgentStateItem]:
        """The chat's agents that mngr lists, in order. Lock held."""
        chat = self._resolve_chat_locked(chat_id)
        member_ids = chat.member_agent_ids if chat is not None else ()
        return [agent for agent in (self._agents.get(member_id) for member_id in member_ids) if agent is not None]

    def _recurrence_of_chat_taken_up_locked(self, chat_id: ChatId) -> int:
        """The recurrence a chat taken up is entered as, read off the labels of its agents mngr lists. Lock held."""
        return recurrence_of_chat_taken_up(self._listed_members_locked(chat_id))

    def _names_no_chat_locked(self, chat_id: ChatId) -> bool:
        """Whether an id names nothing this process knows: no chat being created, no agent mngr lists, and no
        record's member. A chat named to take up that is gone so is no chat at all, decided on this process's own view
        of mngr's agents rather than on a fresh listing. Lock held."""
        return (
            chat_id not in self._provisional_chats
            and str(chat_id) not in self._agents
            and self._record_naming_locked(str(chat_id)) is None
        )

    def _chat_status_locked(self, chat_id: ChatId, agent: AgentStateItem) -> ChatStatus:
        """The status of a chat that is not converging, from its active agent, as its snapshot reports it. Lock held."""
        return _status_of_active_agent(
            agent,
            bool(self._pending_permission_ids_by_agent.get(agent.id)),
            _is_active_agent_busy(agent, bool(self._background_tasks_by_chat.get(chat_id, ()))),
            self._is_interrupted_locked(agent.id, self._is_connecting_locked(agent.id)),
        )

    def _stored_recurrence_answer_locked(
        self, chat_id: ChatId, finished: FinishedRecurrenceRequest, sight: ActiveAgentSight | None
    ) -> RecurrenceAnswer:
        """The answer the key's last finished call got, for a repeat of that call: a ``started`` one under the names
        the chat has now, or, while only this process's view lags mngr, which lists the chat's agent, under the names
        it was given under. Lock held."""
        match finished.answer:
            case FailedRecurrenceAnswer() as failed:
                return RecurrenceFailed(answer=failed)
            case StartedRecurrenceAnswer() as started:
                named = self._started_recurrence_locked(chat_id, started)
                if named is not None:
                    return named
                if sight is ActiveAgentSight.LISTED and started.name is not None and started.display_name is not None:
                    return RecurrenceStarted(chat_id=chat_id, answer=started)
                raise RecurrenceNotReadyError(chat_id)
            case _ as unreachable:
                assert_never(unreachable)

    def _started_recurrence_locked(self, chat_id: ChatId, answer: StartedRecurrenceAnswer) -> RecurrenceStarted | None:
        """A ``started`` answer under the names the chat has now, which a caller records and cannot compute: a
        rename taken since the chat was minted shows in them; None when the chat runs on no agent this chat app
        tracks, whose names there are none to give. Lock held."""
        chat = self._resolve_chat_locked(chat_id)
        agent = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
        if agent is None:
            return None
        return RecurrenceStarted(
            chat_id=chat_id,
            answer=answer.model_copy_update(
                to_update(answer.field_ref().name, agent.name),
                to_update(answer.field_ref().display_name, agent.labels.get("display_name") or agent.name),
            ),
        )

    def _first_recurrence_account_refusal(self, call: RecurrenceCall) -> RecurrenceRefused | None:
        """The refusal of a call that would create its key's chat on an account that cannot run it, or None when
        the account can."""
        try:
            self._creation_target(ChatKind.AGENT, call.account or "", None)
        except NoProviderAccountError as e:
            return RecurrenceRefused(reason=RecurrenceRefusalReason.NO_ACCOUNT, detail=str(e))
        except AgentCreationError as e:
            return RecurrenceRefused(reason=RecurrenceRefusalReason.ACCOUNT_UNAVAILABLE, detail=str(e))
        return None

    def _resume_handoffs(self) -> None:
        """Pick every unfinished switch up where the last process left it."""
        if self._handoff_capabilities is None:
            return
        with self._lock:
            calls_handoff_ids = self._recurrence_calls_handoff_ids_locked()
            unfinished = [
                (chat_id, record.converging)
                for chat_id, record in self._chat_record_by_id.items()
                if record.converging is not None
                and record.converging.phase is not HandoffPhase.FAILED
                and record.converging.transition_id not in calls_handoff_ids
            ]
        for chat_id, transition in unfinished:
            if transition is None:
                continue
            _loguru_logger.info("Resuming the switch of chat {} from the {} phase", chat_id, transition.phase.value)
            if isinstance(transition, ChatRebindRecord):
                self._spawn_rebind(chat_id, transition.rebind_id)
            else:
                self._spawn_handoff(chat_id, transition.handoff_id)

    def _recurrence_calls_handoff_ids_locked(self) -> frozenset[str]:
        """The replacements the pointer file names as calls in flight, and those of the calls being settled, which
        stay on the record after the file is closed until their held sends are delivered: only a recurrence may
        finish them. Lock held."""
        entries = self._keyed_chats_locked().chats.values()
        in_flight = [entry.in_flight for entry in entries if entry.in_flight is not None]
        settled = [settle.in_flight for settle in self._recurrence_settles_by_key.values()]
        return frozenset(call.handoff_id for call in (*in_flight, *settled) if call.handoff_id is not None)

    def _read_chat_record(self, chat_id: ChatId) -> ChatRecord | None:
        with self._lock:
            return self._chat_record_by_id.get(chat_id)

    def _write_record_locked(self, record: ChatRecord) -> None:
        """Persist a record and make it the one the manager resolves by. Lock held."""
        self._chat_record_store.write(record)
        self._chat_record_by_id[record.chat_id] = record
        self._records_changed.notify_all()
        self._mark_usage_totals_stale_locked(record)

    def _delete_record_locked(self, chat_id: ChatId) -> None:
        """Drop a record from the store and from what the manager resolves by: the chat is its one agent again. Lock held."""
        self._chat_record_store.delete(chat_id)
        record = self._chat_record_by_id.pop(chat_id, None)
        self._records_changed.notify_all()
        if record is not None:
            self._mark_usage_totals_stale_locked(record)

    def _mark_usage_totals_stale_locked(self, record: ChatRecord) -> None:
        """The chat's segments may have changed: its live agent's running usage totals, which carry every agent's, are
        recounted on the usage poller's next pass. A new live agent (a handoff, a recurrence) starts with none, and
        may reply nothing for a while. Lock held."""
        entry = record.active_entry
        if entry is not None and not is_seed_entry(entry):
            self._usage_totals_stale_agents.add(entry.agent_id)

    def _name_seeded_member_locked(
        self,
        seed_record: ChatRecord,
        account: Account | None,
        harness: HarnessType,
        is_seed_carried_by_first_send: bool,
    ) -> ChatAgentEntry:
        """Mint a seeded chat's first agent and name it on the record ahead of its ``mngr create``. Lock held.

        Named before the create, as a handoff names its successor: the observe stream lists an
        agent as soon as mngr provisions it, well before the create returns, and an agent no
        record names would be listed as a chat of its own until then. A launch with no message
        marks the seed as pending, for the first send to carry. Naming the agent is also what
        takes the seed's first message (``seed_chat``): only a chat with no agent on its record
        has one left to send.
        """
        entry = ChatAgentEntry(
            seq=len(seed_record.agents) + 1,
            agent_id=str(AgentId()),
            lane=account.lane if account is not None else "",
            account_id=account.id if account is not None else "",
            harness=harness,
            started_at=datetime.now(timezone.utc),
        )
        self._write_record_locked(
            seed_record.model_copy_update(
                to_update(seed_record.field_ref().agents, (*seed_record.agents, entry)),
                to_update(seed_record.field_ref().is_seed_pending, is_seed_carried_by_first_send),
            )
        )
        return entry

    def carry_pending_seed(
        self,
        chat_id: ChatId,
        # The harness of the agent the message is for.
        harness: HarnessType,
        message: str,
        deliver: Callable[[str], SendOutcome],
    ) -> SendOutcome:
        """Deliver ``message`` to ``chat_id`` through ``deliver``, with the seeded conversation ahead of it when
        the chat's agent was launched without it (``create_chat`` with no message) and this is the first send
        since, else as given. The seed is marked delivered only once ``deliver`` says the message went through:
        a send the harness refused or could not take yet (its daemon still starting, as it may be right after
        the launch) leaves the conversation for the next send rather than losing it. A slash command is
        delivered as typed and leaves the seed pending, since a block ahead of it would turn the command into
        prose (once it has gone through, a first-run chat's conversation is carried later without the instruction
        to start onboarding: ``mark_command_ahead_of_seed``). So is a message that is not someone's own words
        (``is_spoken_turn``: a request's verdict, a background command's report), which would otherwise carry the
        conversation in place of the next thing the user says. So is a room's send: a room has no agent to need the
        context, and its page shows the seeded conversation as the chat's earlier segments already. One send
        carries the seed at a time: a send that overlaps a carrying one (the route serializes nothing, and two
        clients can post at once) goes as typed, and the seed stays pending for the next send if the carrying one
        was refused."""
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
            is_seed_carried = (
                record is not None
                and record.is_seed_pending
                and chat_id not in self._seed_carries_in_flight
                and not is_slash_command(message)
                and is_spoken_turn(message)
                and harness is not HarnessType.ROOM
            )
            if is_seed_carried:
                self._seed_carries_in_flight.add(chat_id)
            is_command_ahead_of_seed = record is not None and record.is_seed_pending and is_slash_command(message)
        text = seed_context_message(self._chat_files_root / chat_id, message) if is_seed_carried else message
        is_delivered = False
        try:
            outcome = deliver(text)
            is_delivered = outcome.is_delivered
        finally:
            if is_seed_carried:
                self._end_seed_carry(chat_id, is_delivered=is_delivered)
            if is_command_ahead_of_seed and is_delivered:
                mark_command_ahead_of_seed(self._chat_files_root / chat_id)
        return outcome

    def _end_seed_carry(self, chat_id: ChatId, is_delivered: bool) -> None:
        """Free ``chat_id`` for the next send's carry, marking the seed delivered in the same locked step when
        this carry went through: a send arriving between the two would otherwise find the seed still pending
        with no carry in flight, and carry it again."""
        with self._lock:
            self._seed_carries_in_flight.discard(chat_id)
            if not is_delivered:
                return
            record = self._chat_record_by_id.get(chat_id)
            if record is None or not record.is_seed_pending:
                return
            self._write_record_locked(record.model_copy_update(to_update(record.field_ref().is_seed_pending, False)))

    def _withdraw_seeded_member_locked(self, chat_id: ChatId, record_entry: ChatAgentEntry) -> str | None:
        """Take a seeded chat's agent back off its record when its create failed: the chat is seed-only
        again, as a retry and a discard expect to find it. Lock held.

        Returns the agent's id when mngr already lists it (the create provisioned it before
        failing), for the caller to destroy once the lock is released; None otherwise. Such an
        agent is dropped from the tracked state here, as a handoff's retry drops its half-made
        successor: no record names it any more, so until the destroy lands it would be listed
        as a chat of its own.
        """
        record = self._chat_record_by_id.get(chat_id)
        if record is not None and record.entry_for(record_entry.agent_id) is not None:
            remaining = tuple(entry for entry in record.agents if entry.agent_id != record_entry.agent_id)
            # A seed pending for the withdrawn member is pending for nobody: the next launch decides again.
            self._write_record_locked(
                record.model_copy_update(
                    to_update(record.field_ref().agents, remaining),
                    to_update(record.field_ref().is_seed_pending, False),
                )
            )
        if record_entry.agent_id not in self._agents:
            return None
        del self._agents[record_entry.agent_id]
        return record_entry.agent_id

    def _require_transition_locked(self, record: ChatRecord | None, chat_id: ChatId, transition_id: str) -> ChatRecord:
        """The record still carrying the switch ``transition_id`` names; raises the switch's own cancelled error otherwise."""
        transition = record.converging if record is not None else None
        if record is None or transition is None or transition.transition_id != transition_id:
            raise HandoffCancelledError(f"chat {chat_id} no longer carries switch {transition_id}")
        return record

    def _update_record_for_handoff(
        self, chat_id: ChatId, handoff_id: str, apply: Callable[[ChatRecord], ChatRecord]
    ) -> ChatRecord:
        """Replace the record from its current state, under the lock the message route appends held sends under."""
        with self._lock:
            record = self._require_transition_locked(self._chat_record_by_id.get(chat_id), chat_id, handoff_id)
            updated = apply(record)
            self._write_record_locked(updated)
        self._broadcast_chats_updated()
        return updated

    def _update_record_for_rebind(
        self, chat_id: ChatId, rebind_id: str, apply: Callable[[ChatRecord], ChatRecord]
    ) -> ChatRecord:
        """``_update_record_for_handoff`` for a rebind, raising the rebind runner's own cancelled error."""
        try:
            return self._update_record_for_handoff(chat_id, rebind_id, apply)
        except HandoffCancelledError as e:
            raise RebindCancelledError(str(e)) from e

    def _take_next_held_send_for_rebind(self, chat_id: ChatId, rebind_id: str) -> HeldSend | None:
        """``_take_next_held_send`` for a rebind, raising the rebind runner's own cancelled error."""
        try:
            return self._take_next_held_send(chat_id, rebind_id)
        except HandoffCancelledError as e:
            raise RebindCancelledError(str(e)) from e

    def _take_next_held_send(self, chat_id: ChatId, transition_id: str) -> HeldSend | None:
        """Move the oldest held send onto the delivered list, or finish the switch (clear its entry) and return None
        once none remain. Either way the chat's snapshot is pushed: the page reads which listed sends are delivered off
        it, to stand each down once its turn lands.

        A finished rebind on a chat of one agent takes its record with it: a record exists only
        for a chat that has had a handoff, and the agent's ``account`` label is the truth again.
        """
        with self._lock:
            record = self._require_transition_locked(self._chat_record_by_id.get(chat_id), chat_id, transition_id)
            transition = record.converging
            assert transition is not None, "_require_transition_locked returned a record with a switch"
            taken = transition.held_sends[0] if transition.held_sends else None
            if taken is not None:
                self._write_record_locked(record.with_converging(transition.with_oldest_held_send_delivered()))
            elif isinstance(transition, ChatRebindRecord) and len(record.agents) == 1:
                self._delete_record_locked(chat_id)
            else:
                self._write_record_locked(record.with_converging(None))
        self._broadcast_chats_updated()
        return taken

    def _note_agent_relabeled(self, agent_id: str, labels: Mapping[str, str]) -> None:
        """Reflect labels a switch wrote before the observe stream relists the agent.

        A new ``account`` label is the switch itself (a rebind relabels the stopped agent before restarting it on
        the new account): the agent's usage follows it now, its billing and cost history included, so its first
        reply on the new account is charged there, and a harness that writes no usage file (pi) is not left on the
        old account until the app restarts.
        """
        with self._lock:
            agent_state = self._agents.get(agent_id)
            is_account_moved = False
            if agent_state is not None:
                merged = {**agent_state.labels, **labels}
                new_account_id = account_id_of(agent_state.harness, merged)
                is_account_moved = new_account_id != account_id_of(agent_state.harness, agent_state.labels)
                if is_account_moved:
                    self._account_switch_by_agent[agent_id] = AccountSwitchNote(
                        account_id=new_account_id, switched_at=time.time()
                    )
                self._agents[agent_id] = agent_state.model_copy_update(
                    to_update(agent_state.field_ref().labels, merged)
                )
        if is_account_moved:
            self._observe_usage_state(agent_id, broadcast_on_change=False)
        self._broadcast_chats_updated()

    def stop_agent_process(self, agent_info: AgentInfo) -> None:
        """``mngr stop`` one agent and reflect the stop at once: its session's live state is reaped and its
        tracked lifecycle reads stopped before the observe stream confirms it. Raises ``AgentStopError``."""
        with self.letting_go_of_unrecorded_sends(agent_info.id):
            self._run_mngr_stop(agent_info.name)
        with self._lock:
            session = self._session_by_agent.get(agent_info.id)
            agent_state = self._agents.get(agent_info.id)
            if agent_state is not None:
                self._agents[agent_info.id] = agent_state.model_copy_update(
                    to_update(agent_state.field_ref().state, "STOPPED")
                )
        if session is not None:
            session.on_lifecycle_dead()
        self._broadcast_chats_updated()

    def _note_agent_renamed(self, agent_id: str, name: str, labels: Mapping[str, str]) -> None:
        """Reflect an archival rename and its labels before the observe stream relists the agent."""
        with self._lock:
            agent_state = self._agents.get(agent_id)
            if agent_state is not None:
                self._agents[agent_id] = agent_state.model_copy_update(
                    to_update(agent_state.field_ref().name, name),
                    to_update(agent_state.field_ref().labels, {**agent_state.labels, **labels}),
                )
        self._broadcast_chats_updated()

    def _note_agent_created(self, agent_state: AgentStateItem) -> None:
        """Track a successor the moment its create returns, as a chat create does, and start its trackers."""
        with self._lock:
            self._track_created_agent_locked(agent_state)
        self._ensure_activity_tracking(agent_state.id)
        self._ensure_model_tracking(agent_state.id)
        self._broadcast_chats_updated()

    def _track_created_agent_locked(self, agent_state: AgentStateItem) -> None:
        """Track a created agent until the observe stream lists it; one it already lists keeps the listed state."""
        if agent_state.id in self._agent_details_by_id:
            return
        self._agents[agent_state.id] = agent_state
        self._created_unobserved_by_id[agent_state.id] = _CreatedAgentAwaitingObserve(agent=agent_state)

    def _build_successor_create_command(self, spec: SuccessorCreateSpec) -> list[str]:
        """The successor's ``mngr create``: the same builder every chat create uses, plus its membership labels."""
        with self._lock:
            primary = self._agents.get(self._own_agent_id)
            primary_labels = dict(primary.labels) if primary else {}
        # The chat's fast mode travels with it: a successor starts fast when the chat would.
        role_templates = launch_role_templates(self.get_fast_mode_state(spec.chat_id).launches_fast)
        return _build_chat_create_command(
            self._mngr_binary,
            spec.name,
            spec.chat_id,
            spec.agent_id,
            primary_labels,
            spec.harness,
            role_templates,
            spec.project_id,
            _account_binding_args(spec.harness, spec.account_id, self._get_agent_state_dir(spec.agent_id)),
            extra_labels=spec.extra_labels,
            create_template=spec.create_template,
            recurrence=spec.recurrence,
            work_dir=spec.work_dir,
        )

    def _publish_switch(self, chat_id: ChatId, retiring_seq: int, append_successor: Callable[[], object]) -> None:
        if self._switch_publisher is None:
            append_successor()
            return
        self._switch_publisher(chat_id, retiring_seq, append_successor)

    # Chat-level: the verbs (destroy, stop, rename, create).

    def destroy_chat(self, chat_id: ChatId) -> None:
        """Run one ``mngr destroy --force`` naming every agent of a chat that mngr still lists, archived ones
        included, then drop them all at once.

        mngr destroys nothing, and exits 0, when one name it is given matches no agent, so a member
        destroyed by hand is left out of the command. The chat's folder (its record, if it has one,
        and its fast mode) goes with its agents.
        Raises ``AgentDestroyError`` when the chat is unknown, mngr refuses or fails, or the
        folder cannot be removed once the agents are gone (a record left behind would resurrect
        the chat at the next build; the observe stream drops the destroyed agents from the
        tracked state on its own); the caller has already refused the primary services agent,
        which is never a chat.
        """
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            is_active_tracked = chat is not None and chat.active_agent_id in self._agents
            agent_ids = self._destroyed_with_chat_locked(chat) if chat is not None else ()
            listed_agent_ids = tuple(agent_id for agent_id in agent_ids if agent_id in self._agents)
        if chat is None or not is_active_tracked:
            raise AgentDestroyError(f"Chat '{chat_id}' not found")
        result = self._run_mngr_destroy(listed_agent_ids)
        if result.returncode != 0:
            raise AgentDestroyError(f"Failed to destroy chat '{chat_id}': {result.stderr.strip()}")
        try:
            self._chat_record_store.delete(chat_id)
        except ChatRecordError as e:
            raise ChatPartlyDestroyedError(
                f"Destroyed the agents of chat '{chat_id}', but its folder could not be removed: {e}"
            ) from e
        with self._lock:
            self._chat_record_by_id.pop(chat_id, None)
            self._drop_key_of_deleted_chat_locked(chat_id)
        # Reflect the destruction immediately rather than waiting for mngr observe. With the
        # record gone, the first member is its own chat again, so removing it forgets the
        # chat's per-chat records, which is why the members mngr no longer lists are removed too.
        for agent_id in agent_ids:
            self.remove_agent(agent_id)

    def _drop_key_of_deleted_chat_locked(self, chat_id: ChatId) -> None:
        """Drop the key that points at a chat just deleted, so that the key's next call creates a new chat. A call
        or a settle this process is running on the chat is left to close the entry itself, as it does for any chat
        deleted under it. Lock held.

        An entry that cannot be dropped is logged; the key's next call finds the chat gone.
        """
        recurring_chats = self._keyed_chats_locked()
        key = recurring_chats.key_for_chat(chat_id)
        if key is None:
            return
        if key in self._recurrence_calls_by_key:
            return
        try:
            self._write_recurring_chats_locked(recurring_chats.without_key(key))
        except RecurringChatsError as e:
            _loguru_logger.error(
                "Recurring chat {}: its chat {} was deleted, but its entry was not dropped: {}", key, chat_id, e
            )

    def _run_mngr_destroy(self, agent_ids: Sequence[str]) -> FinishedProcess:
        """Run the one ``mngr destroy --force`` naming ``agent_ids``; the caller reads the exit code."""
        return run_local_command_modern_version(
            command=_build_chat_destroy_command(self._mngr_binary, agent_ids),
            cwd=None,
            is_checked=False,
            timeout=DESTROY_TIMEOUT_SECONDS,
        )

    def destroy_agent_process(self, agent_id: str) -> None:
        """``mngr destroy --force`` one agent by id (a handoff's half-made successor). Raises ``AgentDestroyError``."""
        result = self._run_mngr_destroy((agent_id,))
        if result.returncode != 0:
            raise AgentDestroyError(
                f"Failed to destroy agent '{agent_id}' (exit {result.returncode}): {result.stderr.strip()}"
            )

    def _destroyed_with_chat_locked(self, chat: _ResolvedChat) -> tuple[str, ...]:
        """Every agent a chat's destroy names: its members, plus the successor a handoff is still making
        when mngr already lists it (an untracked pre-minted id names nothing to destroy). Lock held."""
        member_ids = chat.record.mngr_agent_ids if chat.record is not None else chat.member_agent_ids
        handoff = chat.handoff
        if handoff is None or handoff.next_agent_id in member_ids or handoff.next_agent_id not in self._agents:
            return member_ids
        return (*member_ids, handoff.next_agent_id)

    def stop_chat(self, chat_id: ChatId) -> None:
        """Run ``mngr stop`` for a chat's active agent: the reversible counterpart to a destroy.

        The agent keeps its transcript and name; a message or the start route brings it back.
        The observe stream reports the STOPPED state on its own. Raises ``AgentStopError`` when
        mngr refuses or fails; the caller has already refused the primary services agent.
        """
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            agent_state = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
        if chat is not None and chat.transition is not None:
            raise ChatConvergingError(_converging_detail_of(chat.transition))
        if agent_state is None:
            raise AgentStopError(f"Chat '{chat_id}' has no agent to stop")
        with self.letting_go_of_unrecorded_sends(agent_state.id):
            self._run_mngr_stop(agent_state.name)

    def _run_mngr_stop(self, agent_name: str) -> None:
        """Run ``mngr stop`` for one agent. Raises ``AgentStopError`` when mngr refuses or fails.

        Stopping rides the same mngr CLI startup and host-lock path as a destroy, so it
        shares the destroy's generous bound.
        """
        result = run_local_command_modern_version(
            command=_build_chat_stop_command(self._mngr_binary, agent_name),
            cwd=None,
            is_checked=False,
            timeout=DESTROY_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            raise AgentStopError(f"Failed to stop agent '{agent_name}': {result.stderr.strip()}")

    def _seed_oom_prioritizer(self) -> None:
        """Seed the prioritizer's per-chat message times from the on-disk message stamps.

        The prioritizer's own recency state is in-memory, so without this a
        restart of the chat app would forget which chats are in active use
        and start every one of them aging from its process-start time. Quietly
        does nothing when nothing has been stamped (a dev/test setup, or a
        workspace where nothing has been messaged yet).
        """
        self._oom_prioritizer.seed_last_message_times(self._message_stamps.read())

    def get_agent_info_by_id(self, agent_id: str) -> AgentInfo | None:
        """Resolve an agent id to its web-UI :class:`AgentInfo` (with resolved dirs), or None."""
        agent_state = self.get_agent_by_id(agent_id)
        if agent_state is None:
            return None
        state_dir = self._get_agent_state_dir(agent_state.id)
        return AgentInfo(
            id=agent_state.id,
            name=agent_state.name,
            state=agent_state.state,
            agent_state_dir=state_dir,
            claude_config_dir=read_claude_config_dir_from_env_file(state_dir),
            labels=agent_state.labels,
            work_dir=agent_state.work_dir,
            harness=agent_state.harness,
        )

    def get_agent_matches_by_id(self, agent_id: str) -> list[AgentMatch]:
        """Return the discovered location of the agent with this id (0- or 1-element).

        Sourced from the live observe stream, so a caller can message the agent
        without running a fresh discovery. Empty when the id is not (yet) in the
        latest snapshot -- the caller falls back to discovery in that case.
        """
        with self._lock:
            match = self._match_by_agent_id.get(agent_id)
            return [match] if match is not None else []

    def is_chat_stopped(self, chat_id: ChatId) -> bool:
        """Whether the chat's active agent is tracked and positively dead (stopped, crashed, shed).

        A chat a send is reviving (its agent marked connecting) is not stopped: the send is
        starting it, and the observe stream has not seen that yet.
        """
        with self._lock:
            chat = self._resolve_chat_locked(chat_id)
            agent = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
            is_reviving = agent is not None and bool(self._connecting_message_ids_by_agent.get(agent.id))
        return agent is not None and is_lifecycle_dead(agent.state) and not is_reviving

    def is_agent_alive(self, agent_id: str) -> bool:
        """Whether the agent's process is not POSITIVELY dead.

        Same rule the activity gate uses: everything outside the dead states counts as alive,
        and an unknown/unobservable lifecycle is non-evidence rather than death. An agent we
        have no record of is treated as dead -- the safe direction for the one caller, the
        antigravity flush, which must never resurrect a stopped agent to deliver its queue.
        """
        with self._lock:
            agent_state = self._agents.get(agent_id)
        return agent_state is not None and not is_lifecycle_dead(agent_state.state)

    def note_agent_alive(self, agent_id: str) -> None:
        """Record that this server just started ``agent_id``, without waiting for observe.

        The observe stream notices a death instantly (a pidfd watcher on the live process)
        but a REVIVAL only on its five-minute full snapshot -- a stopped agent has no pid to
        watch. So after this server itself starts an agent (the start endpoint, or a send
        reviving a not-ready one), the tracked state would stay dead for minutes while the
        agent is demonstrably up. This flips a positively-dead tracked state to WAITING and
        broadcasts; the observe stream stays the authority and overwrites on its next event
        (the same direct-injection precedent as a successful create).
        """
        with self._lock:
            agent_state = self._agents.get(agent_id)
            if agent_state is None or not is_lifecycle_dead(agent_state.state):
                return
            self._agents[agent_id] = agent_state.model_copy_update(to_update(agent_state.field_ref().state, "WAITING"))
        self._broadcast_chats_updated()

    @contextmanager
    def track_connecting_send(
        self, agent_id: str, message_id: str, text: str
    ) -> Generator[Callable[[bool], None], None, None]:
        """Scope one send's delivery. The yielded callable marks the send as waiting for the agent to
        come up (the snapshot's ``is_connecting``), which also lets Stop take it back
        (``withdraw_connecting_sends``) until ``claim_send_for_delivery``; leaving the scope clears both.
        Its argument says whether the send is starting a stopped agent (the snapshot's ``is_waking_up``);
        a later mark without it keeps the send waking."""
        try:
            yield lambda is_waking_up: self._set_send_connecting(agent_id, message_id, text, is_waking_up)
        finally:
            self._end_connecting_send(agent_id, message_id)

    def _waiting_message_ids_locked(self, agent_id: str) -> set[str]:
        return self._connecting_message_ids_by_agent.get(agent_id, set()) - self._withdrawn_message_ids

    def _is_connecting_locked(self, agent_id: str) -> bool:
        return bool(self._waiting_message_ids_locked(agent_id))

    def _is_waking_up_locked(self, agent_id: str) -> bool:
        return not self._waiting_message_ids_locked(agent_id).isdisjoint(self._waking_message_ids)

    def _is_interrupted_locked(self, agent_id: str, is_connecting: bool) -> bool:
        """Whether the chat shows its agent's turn as cut off: a send waking the agent reads as Connecting instead."""
        return agent_id in self._interrupted_agent_ids and not is_connecting

    def clear_interrupted(self, agent_id: str) -> None:
        """Forget that ``agent_id``'s turn was cut off: a message reached it, so it is working again."""
        with self._lock:
            if agent_id not in self._interrupted_agent_ids:
                return
            self._interrupted_agent_ids.discard(agent_id)
        self._broadcast_chats_updated()

    def _set_send_connecting(self, agent_id: str, message_id: str, text: str, is_waking_up: bool) -> None:
        with self._lock:
            if message_id in self._withdrawn_message_ids:
                return
            was_connecting = self._is_connecting_locked(agent_id)
            was_waking_up = self._is_waking_up_locked(agent_id)
            self._connecting_message_ids_by_agent.setdefault(agent_id, set()).add(message_id)
            self._withdrawable_sends_by_agent.setdefault(agent_id, {})[message_id] = text
            if is_waking_up:
                self._waking_message_ids.add(message_id)
            is_changed = not was_connecting or was_waking_up != self._is_waking_up_locked(agent_id)
        if is_changed:
            self._broadcast_chats_updated()

    def _end_connecting_send(self, agent_id: str, message_id: str) -> None:
        with self._lock:
            was_connecting = self._is_connecting_locked(agent_id)
            was_waking_up = self._is_waking_up_locked(agent_id)
            message_ids = self._connecting_message_ids_by_agent.get(agent_id, set()) - {message_id}
            if message_ids:
                self._connecting_message_ids_by_agent[agent_id] = message_ids
            else:
                self._connecting_message_ids_by_agent.pop(agent_id, None)
            self._release_withdrawable_locked(agent_id, message_id)
            self._withdrawn_message_ids.discard(message_id)
            self._waking_message_ids.discard(message_id)
            is_changed = (
                self._is_connecting_locked(agent_id) != was_connecting
                or self._is_waking_up_locked(agent_id) != was_waking_up
            )
        if is_changed:
            self._broadcast_chats_updated()

    def _release_withdrawable_locked(self, agent_id: str, message_id: str) -> None:
        withdrawable = self._withdrawable_sends_by_agent.get(agent_id)
        if withdrawable is None:
            return
        withdrawable.pop(message_id, None)
        if not withdrawable:
            del self._withdrawable_sends_by_agent[agent_id]

    def claim_send_for_delivery(self, agent_id: str, message_id: str) -> bool:
        """Take a connecting send out of Stop's reach just before it is handed to the agent; False when Stop
        already took it back, and it must not be delivered. A send never marked connecting is always claimed."""
        with self._lock:
            if message_id in self._withdrawn_message_ids:
                return False
            self._release_withdrawable_locked(agent_id, message_id)
            return True

    def is_send_withdrawn(self, message_id: str) -> bool:
        """Whether Stop took this connecting send back."""
        with self._lock:
            return message_id in self._withdrawn_message_ids

    def withdraw_connecting_sends(self, agent_id: str) -> tuple[str, ...]:
        """Take back every send still waiting for ``agent_id`` to come up, for Stop to return to the composer.

        Their sends stop waiting and deliver nothing (``claim_send_for_delivery`` refuses them). The
        agent's start, if one is running, is left to finish: it is the message that is withdrawn, not
        the agent. Empty when nothing is waiting.
        """
        with self._lock:
            withdrawable = self._withdrawable_sends_by_agent.pop(agent_id, {})
            self._withdrawn_message_ids.update(withdrawable)
        if withdrawable:
            self._broadcast_chats_updated()
        return tuple(withdrawable.values())

    def send_message_to_agent(
        self, agent_id: AgentId, message: str, is_resent_when_unsure: bool = True
    ) -> SendDelivery | SendFailure:
        """Send a message to the agent with ``agent_id``, using the live location cache.

        The single entry point for messaging an agent: it reads this manager's
        event-fed location for the id and hands it to the `MngrMessenger`, so the
        message skips a fresh mngr discovery whenever the location is already known.
        Returns how the message was delivered (``SendDelivery.RESENT`` for one sent again because
        mngr could not confirm it, unless ``is_resent_when_unsure`` is off), or the failure --
        the harness's own words plus mngr's classification of them, which is what lets the chat
        decide what to offer.
        """
        stops_begun_before_send = self._stops_begun_of(agent_id)
        return self._messenger.send_to_agent(
            agent_id,
            message,
            self.get_agent_matches_by_id(str(agent_id)),
            is_resent_when_unsure,
            lambda: self._stops_begun_of(agent_id) != stops_begun_before_send,
        )

    def _stops_begun_of(self, agent_id: AgentId) -> int:
        with self._lock:
            return self._stops_begun_by_agent.get(str(agent_id), 0)

    def press_key_chord_on_agent(self, agent_id: AgentId, key: str) -> bool:
        """Press a tmux key token (e.g. ``"M-q"``) into the agent's pane, using the live cache.

        The key-chord peer of ``send_message_to_agent``: it reads this manager's event-fed
        location for the id and hands it to the ``MngrMessenger``, which delivers the press
        through mngr's in-process message API (holding the per-agent ``message.lock``, so the
        chord never interleaves with a text send). Returns True on success.
        """
        return self._messenger.press_key_chord_to_agent(agent_id, key, self.get_agent_matches_by_id(str(agent_id)))

    def press_key_reporting_failure(self, agent_id: AgentId, key: str) -> SendFailure | None:
        """``press_key_chord_on_agent`` for a caller that reports why mngr did not press the key: None once pressed."""
        return self._messenger.press_key_reporting_failure(agent_id, key, self.get_agent_matches_by_id(str(agent_id)))

    def lifecycle_state_of(self, agent_id: str) -> str | None:
        """The agent's lifecycle state as mngr last reported it, or None for an agent that is not tracked."""
        with self._lock:
            agent_state = self._agents.get(agent_id)
        return None if agent_state is None else agent_state.state

    def request_agent_compaction(self, agent_id: AgentId, instructions: str | None) -> None:
        """Have mngr compact the agent now, as the idle sweep does. Raises ``SendFailedError`` when it cannot."""
        self._messenger.request_compaction(agent_id, instructions)

    def remove_agent(self, agent_id: str) -> None:
        """Remove an agent from the tracked state and broadcast the update.

        Called after a successful mngr destroy to immediately reflect the destruction
        without waiting for the observe stream. An agent that is its own chat takes the
        chat's per-chat records with it; a member of a recorded chat leaves the chat standing
        (``destroy_chat`` forgets the chat once every member is gone).
        """
        with self._lock:
            self._agents.pop(agent_id, None)
            self._created_unobserved_by_id.pop(agent_id, None)
            self._match_by_agent_id.pop(agent_id, None)
            self._pending_permission_ids_by_agent.pop(agent_id, None)
            self._unrecorded_sends_by_agent.pop(agent_id, None)
            self._resend_locks_by_agent.pop(agent_id, None)
            self._stops_begun_by_agent.pop(agent_id, None)
            is_own_chat = not self._is_recorded_member_locked(agent_id)
        if is_own_chat:
            self._forget_chat(ChatId(agent_id))

        self._stop_activity_tracking(agent_id)
        self._stop_model_tracking(agent_id)
        # The agent is positively gone, so what it held resident goes with it (the whole chat's
        # transcripts when it was the chat's active agent), and so does the codex
        # live-user-turn record keyed by its id.
        self._evict_removed_agent(agent_id)
        drop_live_user_turns(agent_id)
        self._broadcast_chats_updated()

    def rename_chat(self, chat_ref: str, display_name: str) -> None:
        """Give a chat the name a person (or an agent) chose, as ``_rename_chat_now`` does, ahead of any automatic name.

        While it runs the chat no longer counts as wearing a placeholder name, so the namer
        (``chat_naming.py``) neither shows nor makes its own name for it, and a rename the namer
        already started finishes first, so this one lands last.
        """
        chat_key = parse_chat_ref(chat_ref)
        if chat_key is None:
            self._rename_chat_now(chat_ref, display_name)
            return
        with self._lock:
            self._chosen_renames_running_by_chat[chat_key] = self._chosen_renames_running_by_chat.get(chat_key, 0) + 1
        try:
            with self._rename_lock_for(chat_key):
                self._rename_chat_now(chat_ref, display_name)
        finally:
            with self._lock:
                remaining = self._chosen_renames_running_by_chat.pop(chat_key) - 1
                if remaining > 0:
                    self._chosen_renames_running_by_chat[chat_key] = remaining

    def _rename_lock_for(self, chat_id: ChatId) -> threading.Lock:
        with self._lock:
            return self._rename_lock_by_chat.setdefault(chat_id, threading.Lock())

    def _with_recent_renames_locked(self, observed_agents: dict[str, AgentStateItem]) -> dict[str, AgentStateItem]:
        """``observed_agents`` with the renames made here that they predate; a rename they report is let go."""
        shown_agents = dict(observed_agents)
        still_unreported: dict[str, _RecentRename] = {}
        for agent_id, rename in self._recent_rename_by_agent_id.items():
            observed = observed_agents.get(agent_id)
            if observed is None:
                continue
            shown, is_unreported = _observed_with_recent_rename(observed, rename)
            shown_agents[agent_id] = shown
            if is_unreported:
                still_unreported[agent_id] = rename
        self._recent_rename_by_agent_id = still_unreported
        return shown_agents

    def _rename_chat_now(self, chat_ref: str, display_name: str) -> None:
        """Give a chat a new name, keeping its active agent's name pair matched.

        ``chat_ref`` is a chat id (what the chat app's rename route carries) or an agent name,
        so both are resolved here. The display name's canonical form becomes the
        agent's true name and the typed form its ``display_name`` label, the same
        pairing ``mngr create`` establishes. When the canonical form is already
        the agent's name (a display-only change, e.g. "chat 2" -> "Chat 2"),
        only the label is rewritten -- no rename, so nothing embedded in tmux
        sessions or refs moves for a cosmetic change.

        Raises ``AgentRenameError`` when the rename could not be made (so the
        caller can refuse to record the new name anywhere else -- the workspace
        and mngr must never disagree about what a chat is called), and its
        subclass ``AgentNameConflictError`` when the new name collides with
        another agent's (by canonical form; the caller answers 409 so the user
        can retry with a different name).

        A chat with no agent yet (``rename_provisional_chat``) takes the name on
        its provisional record, and one still being created has its agent renamed
        as the create lands. An id belonging to no agent at all has no name to
        diverge from, and returns without running anything.
        """
        if not canonical_agent_name(display_name):
            raise AgentRenameError(f"Chat name '{display_name}' contains no usable characters")

        parsed = parse_chat_ref(chat_ref)
        with self._lock:
            chat = self._resolve_chat_locked(parsed) if parsed is not None else None
            agent_state = self._agents.get(chat.active_agent_id) if chat is not None and chat.active_agent_id else None
            if agent_state is None:
                agent_state = next(
                    (
                        agent
                        for agent in self._agents.values()
                        if agent.name == chat_ref and not self._is_archived_member_locked(agent.id)
                    ),
                    None,
                )
            provisional = self._provisional_chats.get(parsed) if parsed is not None else None
            taken_names = () if agent_state is None else tuple(self._taken_names_locked(agent_state.id))

        if chat is not None and chat.transition is not None:
            raise ChatConvergingError(_converging_detail_of(chat.transition))
        if agent_state is None:
            if provisional is not None:
                self._rename_provisional_chat(provisional.chat_id, display_name)
            else:
                _loguru_logger.warning("No tracked agent for chat ref {}; leaving mngr alone", chat_ref)
            return

        # The services agent runs the workspace itself; its name is the Imbue Studio
        # app's to manage (alongside the host's), not a chat's.
        if agent_state.labels.get("is_primary") == "true":
            raise AgentRenameError("The workspace's services agent cannot be renamed from a chat")

        new_canonical_name = canonical_agent_name(display_name)
        is_display_only = new_canonical_name == agent_state.name
        if not is_display_only and is_name_conflict(display_name, taken_names):
            raise AgentNameConflictError(f"A chat named '{display_name}' already exists; pick another name")

        if is_display_only:
            cmd = _build_chat_display_label_command(self._mngr_binary, agent_state.id, display_name)
        else:
            cmd = _build_chat_rename_command(self._mngr_binary, agent_state.id, display_name)
        try:
            result = run_local_command_modern_version(
                command=cmd,
                cwd=None,
                is_checked=False,
                timeout=_RENAME_TIMEOUT_SECONDS,
            )
        except (OSError, ConcurrencyGroupError) as e:
            _loguru_logger.opt(exception=e).error("Error renaming agent {}", agent_state.id)
            raise AgentRenameError(f"Failed to rename agent '{agent_state.name}': {e}") from e
        if result.returncode != 0:
            raise AgentRenameError(
                f"Failed to rename agent '{agent_state.name}': {_rename_failure_detail(cmd, result)}"
            )

        # Reflect the new name pair immediately rather than waiting for the
        # observe stream to relist, exactly as destroy drops the agent immediately.
        with self._lock:
            renamed = self._agents.get(agent_state.id)
            if renamed is not None:
                self._agents[agent_state.id] = renamed.model_copy_update(
                    to_update(renamed.field_ref().name, new_canonical_name),
                    to_update(renamed.field_ref().labels, {**renamed.labels, "display_name": display_name}),
                )
                earlier = self._recent_rename_by_agent_id.get(agent_state.id)
                self._recent_rename_by_agent_id[agent_state.id] = _RecentRename(
                    stale_names=(
                        *(() if earlier is None else earlier.stale_names),
                        (agent_state.name, agent_state.labels.get("display_name")),
                    ),
                    new_name=new_canonical_name,
                    new_display_name=display_name,
                )
            if chat is not None:
                self._title_override_by_chat.pop(chat.chat_id, None)
        self._broadcast_chats_updated()

    def _rename_provisional_chat(self, chat_id: ChatId, display_name: str) -> None:
        """Give a chat with no agent yet the name on its record, which pages show at once and a create
        launched later takes; one being created now is renamed through mngr as it lands (``_run_creation``).
        A seeded chat keeps the name on its record (``chosen_name``), so a restart of this app before its
        first send keeps it. Raises ``AgentNameConflictError`` for a name another chat has."""
        with self._lock:
            provisional = self._provisional_chats.get(chat_id)
            if provisional is None or provisional.name == display_name:
                return
            if is_name_conflict(display_name, self._taken_names_locked(exclude_agent_id=str(chat_id))):
                raise AgentNameConflictError(f"A chat named '{display_name}' already exists; pick another name")
            provisional = provisional.model_copy_update(to_update(provisional.field_ref().name, display_name))
            self._provisional_chats[chat_id] = provisional
            self._title_override_by_chat.pop(chat_id, None)
            record = self._chat_record_by_id.get(chat_id)
            if record is not None and record.is_seed_only:
                self._write_record_locked(
                    record.model_copy_update(to_update(record.field_ref().chosen_name, display_name))
                )
        self._broadcast_provisional(provisional)

    def has_placeholder_name(self, chat_id: ChatId) -> bool:
        """Whether a chat still wears a name nobody chose for it: a minted "Chat N", or a title it was seeded with
        other than ``MAIN_CHAT_NAME`` (an older Mind app's "Welcome"). A chat still being created counts by the
        name it was minted with; one whose rename by a person or an agent is running does not count."""
        with self._lock:
            if chat_id in self._chosen_renames_running_by_chat:
                return False
            provisional = self._provisional_chats.get(chat_id)
            record = self._chat_record_by_id.get(chat_id)
        if provisional is not None:
            title = provisional.name
        else:
            snapshot = self._chat_snapshot_by_its_own_name(chat_id)
            if snapshot is None:
                return False
            title = snapshot.title
        is_seed_title = record is not None and record.seed_title == title and title != MAIN_CHAT_NAME
        return is_minted_chat_name(title) or is_seed_title

    def resolve_chat_account_binding(self, chat_id: ChatId) -> ChatAccountBinding | None:
        """The harness and account folder a chat runs on, or is being created on; None for a chat this app does
        not know, or whose account is gone.

        Known as soon as a create starts, before mngr lists the agent, so a question about the
        chat can go to its account while the create is still running.
        """
        with self._lock:
            provisional = self._provisional_chats.get(chat_id)
        if provisional is not None:
            return self._account_binding(chat_id, provisional.account_id)
        agent_info = self.get_active_agent_info(chat_id)
        if agent_info is None:
            return None
        account_id = account_id_of(agent_info.harness, agent_info.labels)
        if account_id is None:
            # A chat from before accounts runs on the config dir its env file names.
            return ChatAccountBinding(harness=agent_info.harness, account_dir=agent_info.claude_config_dir)
        return self._account_binding(chat_id, account_id)

    def _account_binding(self, chat_id: ChatId, account_id: str) -> ChatAccountBinding | None:
        if not account_id:
            return None
        try:
            account = resolve_account(account_id)
        except AccountError as e:
            _loguru_logger.debug("Could not resolve the account of chat {}: {}", chat_id, e)
            return None
        harness = harness_for(account)
        return None if harness is None else ChatAccountBinding(harness=harness, account_dir=account_dir(account.id))

    def rename_placeholder_named_chat(self, chat_id: ChatId, display_name: str) -> bool:
        """Rename a chat that still wears a placeholder name, as ``rename_chat`` would; False, running nothing,
        when it has any other name, so an automatic name never replaces one a person or agent chose.
        Raises what ``rename_chat`` raises."""
        with self._rename_lock_for(chat_id):
            if not self.has_placeholder_name(chat_id):
                return False
            self._rename_chat_now(chat_id, display_name)
        return True

    def _start_session_sweep(self) -> None:
        """Start the background sweep that connects tracked agents' live backends once they come up."""
        thread = threading.Thread(target=self._run_session_sweep, daemon=True, name="agent-session-sweep")
        self._session_sweep_thread = thread
        thread.start()

    def _run_session_sweep(self) -> None:
        while not self._session_sweep_stop.is_set():
            self._sweep_sessions_once()
            self._session_sweep_stop.wait(timeout=_SESSION_SWEEP_INTERVAL_SECONDS)

    def _sweep_sessions_once(self) -> None:
        # The thread boundary: an escaping error would end the sweep thread for good.
        try:
            self._reconnect_pending_sessions()
            self._recompute_compacting_agents()
        except Exception as e:
            _loguru_logger.opt(exception=e).error("The agent session sweep failed; retrying on its next pass")

    def _recompute_compacting_agents(self) -> None:
        """Re-derive every agent shown as COMPACTING, so one whose compaction outlived the timeout settles.

        A compaction that never finishes changes no file and emits no event, so nothing else would
        wake the recompute that applies ``PENDING_COMPACTION_TIMEOUT_SECONDS``.
        """
        with self._lock:
            compacting_agent_ids = [
                agent_id
                for agent_id, activity_state in self._activity_state_by_agent.items()
                if activity_state == ActivityState.COMPACTING
            ]
        for agent_id in compacting_agent_ids:
            self._recompute_activity_state(agent_id, broadcast_on_change=True)

    def _reconnect_pending_sessions(self) -> None:
        """Retry the live backend for tracked agents that do not have one yet.

        Without this the retry is purely event-driven, and the one event that matters --
        the agent finishing creation -- arrives BEFORE the backend it needs is up. A codex
        agent's app-server daemon takes seconds to start listening, so the connect attempt
        made at create time always fails, and nothing tried again until some unrelated
        observe event happened along. That is the blank chat and empty model bar that fill
        in "eventually": the wait was never on the daemon, it was on the next event.

        The model bar needs BOTH of its inputs, and they land independently: an identity read
        from the harness's `model_state.json`, and the options to match it against. For a
        dynamic harness the options ARE the live backend's `model/list`, so the bar cannot
        resolve until this connect succeeds -- which is why it is retried early and often
        rather than deferred. Recomputing here is what turns a late connect into a bar: the
        file watcher only fires when the harness rewrites its state file, so options arriving
        afterwards would otherwise sit unused until something unrelated moved.

        Both calls are idempotent -- `ensure_live` is a no-op for most file harnesses (antigravity's
        only starts a background model-list fetch when its account's list is missing or lacks the
        live model), and the recompute suppresses an unchanged broadcast -- so a settled agent costs
        nothing.
        """
        with self._lock:
            tracked = list(self._activity_tracked_agents)
        for agent_id in tracked:
            with self._lock:
                session = self._session_by_agent.get(agent_id)
            if session is not None:
                session.ensure_live()
            # Recompute AND broadcast: options arriving from a late connect change the
            # derived choice with no state-file write to wake the poller, so this sweep
            # is what turns a late connect into a rendered bar.
            self._recompute_model_choice(agent_id, broadcast_on_change=True)

    def _shoulder_tap_available(self, agent_state: AgentStateItem) -> bool:
        """Whether the shoulder-tap button is offered for ``agent_state`` (contract Shoulder-tap).

        The agent's session answers: the shared rule is queued AND nothing Sending; a
        live-connection session (codex) reads its own ledger, which also GREYS the button
        through the interrupt+resend of a tap (the re-sent chips are Sending). No session yet
        (tracking not started) means nothing queued and nothing to tap. Called WITHOUT
        ``_lock`` held (see ``get_chat_snapshots``): ``_session_by_agent`` is read via a
        single ``dict.get``, safe without the lock, and the session's own reads are
        leaf-locked under its own lock, never this one.
        """
        session = self._session_by_agent.get(agent_state.id)
        if session is None:
            return False
        return session.is_tap_available(has_queued=bool(agent_state.queued_messages))

    # Chat-level: provisional chats and naming.

    def get_provisional_chats(self) -> list[ProvisionalChat]:
        """The provisional chats: minted here and not yet agents, in every phase."""
        with self._lock:
            return list(self._provisional_chats.values())

    def get_shown_chat_ids(self) -> list[ChatId]:
        """The id of every chat the pages are shown: the listed chats, then the provisional ones not listed yet."""
        with self._lock:
            listed = [chat.chat_id for _agent, chat in self._listed_chats_locked()]
            return [*listed, *(chat_id for chat_id in self._provisional_chats if chat_id not in listed)]

    def get_provisional_chats_as_shown(self) -> list[ProvisionalChatAsShown]:
        """``get_provisional_chats`` as the pages are sent them, for a client catching up."""
        return [self._provisional_as_shown(provisional) for provisional in self.get_provisional_chats()]

    def get_provisional_chat(self, chat_id: str) -> ProvisionalChat | None:
        parsed = parse_chat_ref(chat_id)
        if parsed is None:
            return None
        with self._lock:
            return self._provisional_chats.get(parsed)

    def get_own_agent_id(self) -> str:
        """Return this server's own agent ID from the environment."""
        return self._own_agent_id

    def _taken_names_locked(self, exclude_agent_id: str | None = None) -> list[str]:
        """Every name in use on the machine's agents. Must be called with lock held.

        Both halves of each agent's name pair count (the ``display_name`` label
        and the true name), plus every in-flight create's name, so a fresh
        allocation or a rename can collide with neither. ``exclude_agent_id``
        leaves one agent out, which is how a rename avoids colliding with the
        agent being renamed.
        """
        taken: list[str] = []
        for agent in self._agents.values():
            if agent.id == exclude_agent_id:
                continue
            taken.append(agent.name)
            display_label = agent.labels.get("display_name")
            if display_label:
                taken.append(display_label)
        for provisional_chat_id, provisional in self._provisional_chats.items():
            # A provisional chat's id is the id its first agent will carry.
            if str(provisional_chat_id) == exclude_agent_id:
                continue
            if provisional.name:
                taken.append(provisional.name)
        return taken

    def _mint_display_name_locked(self, explicit_name: str, is_numbered_when_taken: bool = False) -> str:
        """The display name a new chat gets: ``explicit_name`` when it is free, else the first free
        "Chat N". Raises ``AgentNameConflictError`` for a name already in use, unless
        ``is_numbered_when_taken``, which gives it the first free number instead. Lock held."""
        taken_names = self._taken_names_locked()
        if not explicit_name:
            return first_free_numbered_name(AUTO_NAME_WORD, taken_names)
        if is_numbered_when_taken:
            return first_free_title(explicit_name, taken_names)
        if is_name_conflict(explicit_name, taken_names):
            raise AgentNameConflictError(f"A chat named '{explicit_name}' already exists; pick another name")
        return explicit_name

    def is_first_run_provider_step_pending(self) -> bool:
        """Whether the workspace still owes its owner the first run's "pick your AI" page (``first_run.py``)."""
        return is_provider_step_pending(self._chat_files_root)

    def finish_first_run_provider_step(self) -> None:
        """The owner left the first run's provider page: it is never shown again, and every page reads that."""
        finish_provider_step(self._chat_files_root)
        self._broadcaster.broadcast_accounts_updated()
        self._start_first_run_main_chat()

    def _start_first_run_main_chat(self) -> None:
        """Start the main chat's first agent as the owner leaves the provider page with an account connected, so
        their first pick or message goes to an agent that is already up. The agent is sent nothing and says
        nothing until then. Nothing to start (they skipped, or the chat is already running or gone) is not an
        error, and a launch that is refused leaves the chat awaiting its first send as before."""
        main_chat_id = self._main_chat.read()
        if main_chat_id is None:
            return
        provisional = self.get_provisional_chat(str(main_chat_id))
        if provisional is None or provisional.phase is not ProvisionalChatPhase.AWAITING_FIRST_SEND:
            return
        if not is_first_run_seed(self._chat_files_root / main_chat_id):
            return
        account = choose_default_account(read_index())
        if account is None:
            return
        try:
            self.create_chat("", chat_id=str(main_chat_id), account_id=account.id)
        except (AgentCreationError, AccountError, OSError, ValueError) as e:
            _loguru_logger.warning("Did not start the first-run main chat {}: {}", main_chat_id, e)

    def hand_over_to_first_run_chat(self, turn_text: str, first_message: str) -> CreatedChat | None:
        """Give a first-run main chat nobody has sent to yet what a program inside the workspace left for it:
        ``turn_text`` as one more assistant turn after the turns it was seeded on, and ``first_message`` as the
        message it sends as the user's own when its first agent launches, as a seed's first message is
        (``seed_chat``). Either may be blank. Answers the chat, or None, with nothing taken, when there is no
        such chat (no first-run seed, or its first agent has been launched).

        The chat is launched here for its first message as ``seed_chat`` launches one, so not while the
        provider page is owed. A page already showing the chat reads the new turn when it next loads the
        transcript, which it does once the chat's first agent lands.
        """
        main_chat_id = self._main_chat.read()
        if main_chat_id is None:
            return None
        chat_dir = self._chat_files_root / main_chat_id
        turn = turn_text.strip()
        message = first_message.strip()
        with self._lock:
            provisional = self._provisional_chats.get(main_chat_id)
            record = self._chat_record_by_id.get(main_chat_id)
            if (
                provisional is None
                or provisional.phase is not ProvisionalChatPhase.AWAITING_FIRST_SEND
                or record is None
                or not record.is_seed_only
                or not is_first_run_seed(chat_dir)
            ):
                return None
            if turn:
                self._append_seed_turn_locked(record, SeedTurn(role=SeedRole.ASSISTANT, text=turn))
            if message:
                write_seed_first_message(chat_dir, message)
        if turn:
            # A read of the chat before now left the seed as it was resident.
            self._evict_watcher(str(main_chat_id))
            self._broadcaster.broadcast_suggestions_updated(main_chat_id)
        if message and not self.is_first_run_provider_step_pending():
            self._launch_seeded_chat_for_its_first_message(main_chat_id)
        return CreatedChat(
            chat_id=provisional.chat_id, name=canonical_agent_name(provisional.name), display_name=provisional.name
        )

    def _append_seed_turn_locked(self, record: ChatRecord, turn: SeedTurn) -> None:
        """Write ``turn`` after the turns of a chat that has its seed and no agent yet, and keep the suggestions
        offered under the seed's last turn under the new one. Lock held."""
        chat_dir = self._chat_files_root / record.chat_id
        events = read_seed_events(chat_dir)
        added = seed_events(record.chat_id, (turn,), datetime.now(timezone.utc), first_index=len(events))
        write_seed_file(chat_dir, [*events, *added])
        seed = record.agents[0]
        lengthened = seed.model_copy_update(to_update(seed.field_ref().final_event_count, len(events) + len(added)))
        self._write_record_locked(record.model_copy_update(to_update(record.field_ref().agents, (lengthened,))))
        offered = self._suggestions.read(record.chat_id)
        if offered is None or not events or offered.after_event_id != events[-1]["event_id"]:
            return
        # Forgotten first: a set remembered under the old last turn would be drawn there as one already answered.
        self._suggestions.forget(record.chat_id)
        self._suggestions.write(
            record.chat_id,
            offered.model_copy_update(to_update(offered.field_ref().after_event_id, added[-1]["event_id"])),
        )

    def seed_chat(
        self,
        title: str,
        turns: tuple[SeedTurn, ...],
        first_message: str = "",
        is_first_run: bool = False,
    ) -> CreatedChat:
        """Open a chat on turns no agent wrote (``chat_seed.py``), as a new workspace's first chat is opened.

        The turns become
        the chat's seed segment on disk, its record names the seed as its first member, and the
        chat is listed as a provisional chat awaiting the user's first message, with the
        transcript on its page and a composer under it. Its first agent is launched through
        ``create_chat``: by that first send, on the signed-in account, or, with nothing signed in
        (the page asks for a provider in the composer's place), by the sign-in itself with no
        message, the first send then carrying the seeded conversation (``carry_pending_seed``). The
        seed survives a restart of this app because the record does; the window is opened through
        the shell like a labeled chat's, held until a client is connected.

        ``title`` is the chat's display name, checked like a launch's requested name: one with
        no usable characters raises ``AgentCreationError`` and one already taken raises
        ``AgentNameConflictError`` here, rather than at the first send's ``mngr create``; an
        empty title mints the first free "Chat N".

        ``first_message`` is a message the chat sends as the user's own when its first agent launches
        (the installer leaves ``/install-app <url>`` for a workspace created with an app); blank for none. It is
        kept in a file beside the seed, so it survives a restart of this app, and is sent by the launch
        that gives the chat its first agent (``create_chat``), so it is sent once. With an account
        signed in the chat is launched here, at once; otherwise the sign-in's launch sends it.

        ``is_first_run`` owes the owner the first run's provider page, marked before the
        chat is published so the first page to load already knows, and opens the chat's first conversation as a
        tree (``first_run_tree.py``), at its start, with the start suggestions under the seeded turns
        (``chat_seed.first_run_start_suggestions``). A first-run chat with a first message is not launched here
        while that page is owed: the owner leaving it with an account connected launches the chat
        (``_start_first_run_main_chat``), and that launch sends the message, as a sign-in's does when they
        left it with none.
        """
        explicit_title = explicit_chat_name(title)
        seed_first_message = first_message.strip()
        with self._lock:
            provisional = self._seed_chat_locked(
                explicit_title,
                turns,
                is_recorded_as_main_first=self._main_chat.read() is None,
                first_message=seed_first_message,
            )
            if is_first_run:
                # Only once the chat is this seed's: a taken title owes nothing for the chat that wears it.
                mark_provider_step_pending(self._chat_files_root)
                chat_dir = self._chat_files_root / provisional.chat_id
                mark_first_run_seed(chat_dir)
                write_first_run_tree(chat_dir, FirstRunTreeStep.START, is_tour_asked=False)
                self._suggestions.write(provisional.chat_id, first_run_start_suggestions(provisional.chat_id, turns))
        self._publish_seeded_chat(provisional)
        if is_first_run:
            # A page that read the accounts before this seed does not know the provider page is owed.
            self._broadcaster.broadcast_accounts_updated()
        if seed_first_message and not (is_first_run and self.is_first_run_provider_step_pending()):
            self._launch_seeded_chat_for_its_first_message(provisional.chat_id)
        return CreatedChat(
            chat_id=provisional.chat_id, name=canonical_agent_name(provisional.name), display_name=provisional.name
        )

    def _launch_seeded_chat_for_its_first_message(self, chat_id: ChatId) -> None:
        """Launch a chat seeded with a first message on the signed-in account, so the message is sent at once.

        With nothing signed in the chat waits as any seeded chat does, and the launch the sign-in makes sends the
        message. Any other refusal is logged rather than raised: the seed has been taken, and the message stays
        beside it for the next launch.
        """
        try:
            self.create_chat("", chat_id=str(chat_id))
        except NoProviderAccountError:
            return
        except (AgentCreationError, ChatRecordError, OSError) as e:
            _loguru_logger.warning(
                "Chat {}: not launched as it was seeded ({}); its first message waits for the next launch", chat_id, e
            )

    def _seed_chat_locked(
        self,
        explicit_title: str,
        turns: tuple[SeedTurn, ...],
        is_recorded_as_main_first: bool,
        first_message: str = "",
    ) -> ProvisionalChat:
        """Write a seeded chat's seed and record and list it as provisional, for ``_publish_seeded_chat`` to announce.
        ``is_recorded_as_main_first`` makes it the main chat before any of its files are written, and
        ``first_message`` is kept beside the seed for the chat's first launch to send. Raises
        ``AgentNameConflictError`` for a title already in use. Lock held."""
        chat_id = ChatId(str(AgentId()))
        now = datetime.now(timezone.utc)
        events = seed_events(chat_id, turns, now)
        display_name = self._mint_display_name_locked(explicit_title)
        if is_recorded_as_main_first:
            self._main_chat.write(chat_id)
        record = ChatRecord(
            chat_id=chat_id,
            agents=(
                ChatAgentEntry(
                    seq=1,
                    agent_id=str(chat_id),
                    lane="",
                    account_id="",
                    harness=HarnessType.SEED,
                    started_at=now,
                    ended_at=now,
                    final_event_count=len(events),
                ),
            ),
            seed_title=display_name,
        )
        write_seed_file(self._chat_files_root / chat_id, events)
        if first_message:
            write_seed_first_message(self._chat_files_root / chat_id, first_message)
        self._write_record_locked(record)
        provisional = ProvisionalChat(
            chat_id=chat_id,
            name=display_name,
            phase=ProvisionalChatPhase.AWAITING_FIRST_SEND,
            is_seeded=True,
        )
        self._provisional_chats[chat_id] = provisional
        return provisional

    def _publish_seeded_chat(self, provisional: ProvisionalChat) -> None:
        """Push a newly seeded chat and the list that holds it to every client, and have its window opened."""
        self._broadcast_provisional(provisional)
        self._broadcast_chats_updated()
        self._auto_open.request_open(provisional.chat_id)

    # CLEANUP: drop the upgrade main chat (this method, ``MainChatStore.is_file_never_written``, and
    # ``MAIN_CHAT_INTRODUCTION``) once no workspace from before minds-v0.9.0 is left to update.
    def _open_main_chat_on_upgrade_locked(self) -> ProvisionalChat | None:
        """On the first read of the agent list, give a workspace that had chats before there was a main chat
        (``main_chat.py``) a main chat of its own: a "Main" chat an interrupted opening left, else a new one; the
        new chat to publish, or None. Its callers run it only as the agent list becomes known, so it runs before
        the opener of a new workspace's welcome chat can. Lock held."""
        if self._is_secondary or not self._is_agent_list_known or not self._main_chat.is_file_never_written():
            return None
        candidate_ids = {candidate.chat_id for candidate in self._main_chat_candidates_locked()}
        if not candidate_ids:
            return None
        left_by_an_interrupted_opening = sorted(
            chat_id
            for chat_id, record in self._chat_record_by_id.items()
            if chat_id in candidate_ids and record.is_seeded and record.seed_title == MAIN_CHAT_NAME
        )
        if left_by_an_interrupted_opening:
            self._main_chat.write(left_by_an_interrupted_opening[0])
            return None
        try:
            provisional = self._seed_chat_locked(
                MAIN_CHAT_NAME, MAIN_CHAT_INTRODUCTION, is_recorded_as_main_first=False
            )
        except (AgentNameConflictError, OSError) as e:
            _loguru_logger.warning("Did not open a new main chat: {}", e)
            return None
        self._main_chat.write(provisional.chat_id)
        return provisional

    def mint_awaiting_chat(
        self, account_id: str, name: str = "", labels: Mapping[str, str] | None = None
    ) -> ProvisionalChat:
        """Mint a chat with no seed that waits for its first send (post-launch-paths plan section 3.7).

        What an intake falls back to when it cannot launch a new chat at once: a draft into a new
        chat, or a first message with nothing signed in. The chat is listed as provisional in the
        ``awaiting_first_send`` phase under ``name`` (a minted "Chat N" when none is given; a taken name
        raises ``AgentNameConflictError``), with the account the intake resolved (or none) and the extra
        ``labels`` its create will carry, and its page shows an empty conversation with the composer; the
        first send launches it through ``create_chat`` by ``chat_id``. It has no record, so a restart of
        this app drops it.
        """
        with self._lock:
            provisional = self._mint_awaiting_chat_locked(account_id, name, labels)
        self._broadcast_provisional(provisional)
        self._broadcast_chats_updated()
        return provisional

    def awaiting_chat_for_empty_list(self) -> ProvisionalChat:
        """A chat for a chat list that has none to show: one already waiting for its first send, else a new one.

        The chat list is never left open empty; it shows this chat, which launches on the first message sent in it.
        Handing back a waiting chat keeps two lists that open empty at once from minting two.
        """
        with self._lock:
            for provisional in self._provisional_chats.values():
                if provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND and not provisional.is_seeded:
                    return provisional
            minted = self._mint_awaiting_chat_locked("")
        self._broadcast_provisional(minted)
        self._broadcast_chats_updated()
        return minted

    def _mint_awaiting_chat_locked(
        self, account_id: str, name: str = "", labels: Mapping[str, str] | None = None
    ) -> ProvisionalChat:
        chat_id = ChatId(str(AgentId()))
        provisional = ProvisionalChat(
            chat_id=chat_id,
            name=self._mint_display_name_locked(name),
            account_id=account_id,
            labels=dict(labels or {}),
            phase=ProvisionalChatPhase.AWAITING_FIRST_SEND,
        )
        self._provisional_chats[chat_id] = provisional
        return provisional

    @property
    def suggestion_store(self) -> ChatSuggestionStore:
        """Where chats' next-step suggestions are kept, for what works them out to store them through."""
        return self._suggestions

    def get_chat_suggestions(self, chat_id: ChatId) -> ChatSuggestions | None:
        """The next-step suggestions stored for the chat (``suggestions.py``), or None when it has none."""
        return self._suggestions.read(chat_id)

    def get_remembered_suggestions(self, chat_id: ChatId) -> tuple[ChatSuggestions, ...]:
        """Every set of next-step suggestions remembered for the chat (``suggestion_store.py``), oldest first."""
        return self._suggestions.remembered(chat_id)

    def get_first_run_tree_step(self, chat_id: ChatId) -> FirstRunTreeStep | None:
        """Where the chat's first conversation stands in its tree (``first_run_tree.py``); None for any chat but
        the one a first-run workspace opened on."""
        with self._lock:
            tree = self._first_run_tree_locked(chat_id)
        return None if tree is None else tree.step

    def advance_first_run_tree(self, chat_id: ChatId, message: str) -> FirstChatSuggestionId | None:
        """Move a first-run chat's tree on by a message the chat took from its user, given as the user's own
        words; any other chat has no tree to move. A slash command is a word to the harness rather than a turn of
        the conversation, and moves nothing. A message that ends the tree is pushed to every page at once, with
        the chat list (``get_first_conversation_state``). Answers the suggestion of the first conversation the
        message picked (``picked_first_run_suggestion``), or None."""
        if is_slash_command(message):
            return None
        with self._lock:
            tree = self._first_run_tree_locked(chat_id)
            if tree is None:
                return None
            picked = picked_first_run_suggestion(tree, self._suggestions.read(chat_id), message)
            next_tree = next_first_run_tree(tree, message)
            if next_tree.step is tree.step:
                return picked
            write_first_run_tree(
                self._chat_files_root / chat_id, next_tree.step, is_tour_asked=next_tree.is_tour_asked
            )
        if next_tree.step is FirstRunTreeStep.DONE:
            self._broadcast_chats_updated()
        return picked

    def get_first_conversation_state(self) -> FirstConversationState:
        """Whether the workspace's first conversation is still following its tree, and whether an older build ended it
        on the pick that asked to see what Studio can do: what the trees of the first-run chats this app lists say
        (``first_run_tree.py``). The shell shows nothing of its own while the conversation is pending, and runs its
        show-around tour on the agent's work after that pick. A first-run chat that is gone says nothing, whatever its
        record still says."""
        with self._lock:
            tree_by_chat_id: dict[ChatId, FirstRunTree] = {}
            for chat_id, record in self._chat_record_by_id.items():
                tree = self._first_run_tree_locked(chat_id) if record.is_seeded else None
                if tree is not None and (tree.step is not FirstRunTreeStep.DONE or tree.is_tour_asked):
                    tree_by_chat_id[chat_id] = tree
            if not tree_by_chat_id:
                return FirstConversationState(is_pending=False, is_tour_asked=False)
            listed_ids = set(self._provisional_chats)
            listed_ids.update(chat.chat_id for _agent, chat in self._listed_chats_locked())
            listed_trees = [tree for chat_id, tree in tree_by_chat_id.items() if chat_id in listed_ids]
        return FirstConversationState(
            is_pending=any(tree.step is not FirstRunTreeStep.DONE for tree in listed_trees),
            is_tour_asked=any(tree.is_tour_asked for tree in listed_trees),
        )

    def is_welcome_unanswered(self, chat_id: ChatId) -> bool:
        """Whether the chat is the welcome chat, the seeded chat a first-run workspace opened on
        (``first_boot_welcome.py``), with nothing yet answered to its welcome: its tree still at the start."""
        with self._lock:
            record = self._chat_record_by_id.get(chat_id)
            if record is None or not record.is_seeded:
                return False
            tree = self._first_run_tree_locked(chat_id)
            return tree is not None and tree.step is FirstRunTreeStep.START

    def _first_run_tree_locked(self, chat_id: ChatId) -> FirstRunTree | None:
        chat_dir = self._chat_files_root / chat_id
        if not is_first_run_seed(chat_dir):
            return None
        record = self._chat_record_by_id.get(chat_id)
        return read_first_run_tree(chat_dir, is_awaiting_first_agent=record is not None and record.is_seed_only)

    def get_fast_mode_state(self, chat_id: ChatId) -> ChatFastModeState:
        """The chat's fast mode (``chat_fast_mode.py``): what it chose, else the workspace's default for a new chat."""
        state = read_fast_mode_state(self._chat_files_root / chat_id)
        if state is not None:
            return state
        return ChatFastModeState(mode=self._chat_settings.read().fast_mode_default)

    def set_fast_mode_state(self, chat_id: ChatId, state: ChatFastModeState) -> None:
        """Record the chat's fast mode; the page applies the speed itself through the model switch."""
        write_fast_mode_state(self._chat_files_root / chat_id, state)

    def get_autocompact_state(self, chat_id: ChatId) -> ChatAutocompactState:
        """The chat's idle compaction setting (``chat_autocompact.py``): what it chose, else the workspace's default."""
        state = read_autocompact_state(self._chat_files_root / chat_id)
        if state is not None:
            return state
        return self._default_autocompact_state()

    def _default_autocompact_state(self) -> ChatAutocompactState:
        """What a chat with no setting of its own reads: the workspace's ``autocompact_default``."""
        return ChatAutocompactState(is_enabled=self._chat_settings.read().autocompact_default)

    def set_autocompact_state(self, chat_id: ChatId, state: ChatAutocompactState) -> None:
        """Record the chat's idle compaction setting, and relabel the chat's agent to match.

        The file is what the sweep reads; the ``autocompact`` label only shows the setting in
        ``mngr list``, so a failed relabel is only logged.
        """
        with self._autocompact_toggle_lock:
            write_autocompact_state(self._chat_files_root / chat_id, state)
            _loguru_logger.info("autocompact: toggle chat={} enabled={}", chat_id, state.is_enabled)
            with self._lock:
                chat = self._resolve_chat_locked(chat_id)
                agent_id = chat.active_agent_id if chat is not None and chat.active_agent_id in self._agents else None
            if agent_id is not None:
                self._relabel_autocompact(chat_id, agent_id, state)

    def _relabel_autocompact(self, chat_id: ChatId, agent_id: str, state: ChatAutocompactState) -> None:
        try:
            result = run_local_command_modern_version(
                command=relabel_autocompact_command(self._mngr_binary, agent_id, state),
                cwd=None,
                is_checked=False,
                timeout=_RENAME_TIMEOUT_SECONDS,
            )
        except (OSError, ConcurrencyGroupError) as e:
            _loguru_logger.warning("autocompact: could not relabel agent {} of chat {}: {}", agent_id, chat_id, e)
            return
        if result.returncode != 0:
            reason = mngr_failure_reason("label", result, _RENAME_TIMEOUT_SECONDS)
            _loguru_logger.warning("autocompact: could not relabel agent {} of chat {}: {}", agent_id, chat_id, reason)
            return
        key, _separator, value = state.label.partition("=")
        self._note_agent_relabeled(agent_id, {key: value})

    def knows_chat(self, chat_id: ChatId) -> bool:
        """Whether the id names a chat this manager lists: a running one, a recorded one, or a provisional one."""
        with self._lock:
            if chat_id in self._provisional_chats or chat_id in self._chat_record_by_id:
                return True
            # A tracked agent is a chat of its own unless a record holds it as a member.
            return str(chat_id) in self._agents and self._chat_id_of_agent_locked(str(chat_id)) == chat_id

    def _fast_mode_for_launch_locked(self, chat_id: ChatId) -> ChatFastModeState:
        """The fast mode a launch starts the chat's agent in, written to the chat's folder the first time. Lock held."""
        state = read_fast_mode_state(self._chat_files_root / chat_id)
        if state is None:
            state = ChatFastModeState(mode=self._chat_settings.read().fast_mode_default)
            write_fast_mode_state(self._chat_files_root / chat_id, state)
        return state

    def _autocompact_for_launch_locked(self, chat_id: ChatId) -> ChatAutocompactState:
        """The idle compaction setting a launch labels the agent with, written to the chat's folder at first. Lock held."""
        state = read_autocompact_state(self._chat_files_root / chat_id)
        if state is None:
            state = self._default_autocompact_state()
            write_autocompact_state(self._chat_files_root / chat_id, state)
        return state

    def discard_provisional_chat(self, chat_id: str) -> bool:
        """Drop a provisional chat: one awaiting its first send (its seed goes with it), one whose create
        failed, or one being created, which is gone from every page at once and whose agent is destroyed
        as its create lands (``_run_creation``). Returns whether anything was dropped."""
        parsed = parse_chat_ref(chat_id)
        if parsed is None:
            return False
        with self._lock:
            provisional = self._provisional_chats.get(parsed)
            if provisional is None:
                return False
            del self._provisional_chats[parsed]
            # Under the same lock as the removal, so a page's connect-time replay finds the chat in one list or both.
            self._prune_recent_discards_locked()
            self._recent_discards[parsed] = (provisional, time.monotonic())
            if provisional.phase is ProvisionalChatPhase.CREATING:
                self._abandoned_creates.add(parsed)
            else:
                self._creation_settled_by_chat.pop(parsed, None)
                record = self._chat_record_by_id.get(parsed)
                # A failed create has already written the chat's fast mode into its folder.
                if record is None or record.is_seed_only:
                    self._delete_record_locked(parsed)
        self._auto_open.forget(parsed)
        held_sends = self._provisional_as_shown(provisional).held_sends
        self._suggestions.forget(parsed)
        self._broadcaster.broadcast_provisional_chat_completed(
            chat_id=parsed, success=False, error=None, held_sends=held_sends
        )
        self._broadcast_chats_updated()
        return True

    def _prune_recent_discards_locked(self) -> None:
        cutoff = time.monotonic() - _DISCARD_REPLAYED_SECONDS
        for chat_id in [key for key, (_, discarded_at) in self._recent_discards.items() if discarded_at < cutoff]:
            del self._recent_discards[chat_id]

    def get_connect_replay(self) -> ConnectReplay:
        """What a page that connects is told before the chat list: the provisional chats, then the chats deleted
        lately, each with the messages dropped with it (a page whose socket was down then puts its own back). The
        discards are read second, so a chat deleted between the two reads is among them, and the page, told of it after
        its record, drops the record again."""
        provisional_chats = self.get_provisional_chats_as_shown()
        with self._lock:
            self._prune_recent_discards_locked()
            discarded = [provisional for provisional, _ in self._recent_discards.values()]
        return ConnectReplay(
            provisional_chats=tuple(provisional_chats),
            discarded_chats=tuple(
                DiscardedChat(chat_id=chat.chat_id, held_sends=self._provisional_as_shown(chat).held_sends)
                for chat in discarded
            ),
        )

    def create_chat(
        self,
        requested_name: str,
        extra_role_templates: tuple[str, ...] = (),
        project_id: str = "",
        account_id: str = "",
        chat_id: str = "",
        message: str = "",
        labels: Mapping[str, str] | None = None,
        model_pick: ModelPick | None = None,
        kind: ChatKind = ChatKind.AGENT,
        message_id: str = "",
        on_message_delivered: Callable[[ChatId, str], None] | None = None,
        create_template: CreateTemplate = CHAT_ROLE_TEMPLATE,
        recurring_chat_id: ChatId | None = None,
    ) -> CreatedChat:
        """Create a chat, as an agent in the primary agent's work dir on the given harness.

        Returns the chat's id (its first agent's, minted before the create) together with the
        chat's name pair: the human-readable display name and its canonical true name (see
        ``imbue.chat.naming``). An empty ``requested_name`` mints the first free "Chat N"
        here, whatever harness the account runs on, server-side, under the same lock that
        registers the in-flight create -- so two simultaneous creates cannot both mint
        "Chat 1".

        ``chat_id`` names a chat minted earlier (one whose create failed, or a seeded chat
        awaiting its first send): it is launched under that id and keeps the name and project
        it was minted with, so the window the shell opened for it becomes the chat. Any other
        id is refused, and so is a ``requested_name`` or ``project_id`` beside it, which the
        launch would otherwise silently override.

        The harness comes from the account, not from the caller: it is the name of the
        create template stacked on top, and the `chat` role template supplies everything
        else, so a new harness needs no new method here. ``project_id`` is the project the
        chat was created inside, which
        becomes the agent's ``project`` label -- the project it starts out filed in
        (see ``_chat_project_label``); empty keeps the primary agent's inherited label.

        Raises ``AgentNameConflictError`` when an explicitly requested name collides
        with an existing agent or an in-flight create (by canonical form -- the same
        collision mngr itself would reject).

        ``account_id`` binds the chat to one signed-in account; empty picks the most recently
        used one. With no accounts at all the create is refused with ``NoProviderAccountError``
        (the chat root offers the provider chooser before it creates), and one naming an account
        that has since been signed out with ``SignedOutAccountError``.

        ``message`` is the first message the chat sends once it runs, delivered by ``mngr
        create --message`` after the harness signals readiness; a chat that starts with no
        message sends none and waits for the user. A chat minted
        earlier keeps the message it was minted with, so a launch that names one beside
        ``chat_id`` is refused like a name; the exception is a seeded chat awaiting its first send, whose
        message is exactly what the launch brings: the user's first words, or nothing when the sign-in
        that made an account launches it ahead of them, in which case the first send carries the seeded
        conversation (``carry_pending_seed``). A seeded chat that was given a first message of its own
        (``seed_chat``) sends that one first, whoever launches it, and exactly once: it is read only for a chat
        whose record names no agent yet, so the launch that names one takes it, a failed create (which takes its
        agent back off the record) leaves it for the retry, and nothing after a landed create reads it again. The
        words the launch itself brought follow it through the send path once the agent is up. That message is
        delivered like the user's first words, the seeded conversation ahead of it, except that a slash command
        goes as it is and leaves the conversation for the first send after it, which the launch's own words are
        when it brought any (``_settle_new_chat``). A room takes no such message: it has no agent to act on one.

        ``labels`` ride the create as extra ``--label``s, for a caller outside the workspace
        that wants the chat's window surfaced (``auto_open``); one that restates a label the app
        sets itself (``APP_OWNED_LABEL_KEYS``) is refused. They are kept on the provisional
        record like the message, so a relaunch by ``chat_id`` (the page's "Try again") creates
        with the same labels and refuses new ones.

        ``model_pick`` is the model the chat runs on. It is applied once the agent is up, so
        with a pick the create is silent and the message is delivered afterwards through the
        send path, the way a handoff's successor gets its prompt; a pick the agent refuses is
        logged and the chat runs on its harness's default.

        ``kind`` makes the chat a room instead: its agent is the room's reader on the ``room`` harness, bound
        to no account, so ``account_id`` and ``model_pick`` are refused beside it, and its first message is
        appended to the room once the agent is up.

        ``create_template`` is the role template the agent is built from in place of ``chat``.

        ``recurring_chat_id`` is the id a call of ``new_recurrence`` minted for the chat it creates, which the
        pointer file names already; the chat is created under it, and its agent carries the id of the chat's first
        recurrence and its number, 1. A program's title is fixed, so one another chat holds takes the first free
        number ("Updates 2") rather than refuse the create. A create that fails keeps no provisional chat, and the
        account is not recorded as the most recently used one.
        """
        extra_labels = dict(labels or {})
        account, harness = self._creation_target(kind, account_id, model_pick)

        explicit_name = explicit_chat_name(requested_name)
        if chat_id and (explicit_name or project_id or extra_labels):
            raise AgentCreationError(
                f"Chat {chat_id} keeps the name and project it was minted with, and its create's labels; "
                "a launch cannot rename, refile, or relabel it"
            )
        owned_keys = sorted(APP_OWNED_LABEL_KEYS.intersection(extra_labels))
        if owned_keys:
            raise AgentCreationError(f"The chat app sets {', '.join(owned_keys)} itself; a create cannot restate them")

        # The first message a seeded chat was given to send (``seed_chat``), when this launch is the one that sends it.
        seed_first_message = ""
        # Whether no launch has tried that message before this one (a retry after a failed create sends it again).
        is_first_try_of_seed_first_message = False
        # Name resolution and the provisional record's registration happen under one lock
        # hold, so a concurrent create sees this one's name as taken (and vice versa).
        with self._lock:
            work_dir = self._resolve_agent_work_dir(self._own_agent_id)
            if work_dir is None:
                raise AgentCreationError(f"Cannot determine work directory for primary agent {self._own_agent_id}")
            primary = self._agents.get(self._own_agent_id)
            primary_labels = dict(primary.labels) if primary else {}

            seed_record: ChatRecord | None = None
            # The sends a failed create kept, which its retry delivers like the first attempt would have.
            carried_held_sends: tuple[HeldSend, ...] = ()
            if chat_id:
                provisional = self._provisional_chats.get(ChatId(chat_id))
                if provisional is None or provisional.phase is ProvisionalChatPhase.CREATING:
                    raise AgentCreationError(f"Chat {chat_id} is not waiting to be launched")
                if provisional.is_seeded:
                    # A seeded chat's agent joins the seed on the record rather than taking the
                    # chat's id, whether this is its first send (the message is the launch's to
                    # bring) or a retry after a failed one (the message is the send it kept).
                    seed_record = self._chat_record_by_id.get(provisional.chat_id)
                    if seed_record is None or not seed_record.is_seed_only:
                        raise AgentCreationError(f"Chat {chat_id} has no seed to continue from")
                    if provisional.phase is not ProvisionalChatPhase.AWAITING_FIRST_SEND:
                        if message:
                            raise AgentCreationError(
                                f"Chat {chat_id} keeps the first message it was minted with; a launch cannot reseed it"
                            )
                        message = provisional.message
                    if harness is not HarnessType.ROOM:
                        seed_first_message = read_seed_first_message(self._chat_files_root / provisional.chat_id)
                        is_first_try_of_seed_first_message = (
                            provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND
                        )
                elif provisional.phase is ProvisionalChatPhase.AWAITING_FIRST_SEND:
                    # An unseeded chat awaiting its first send (an intake that could not launch at once,
                    # ``chat_intakes.py``) is launched by whatever its launch brings: the first message, or
                    # nothing, for an intake that arrived with no text and no account.
                    pass
                elif message:
                    raise AgentCreationError(
                        f"Chat {chat_id} keeps the first message it was minted with; a launch cannot reseed it"
                    )
                else:
                    message = provisional.message
                launched_chat_id = provisional.chat_id
                carried_held_sends = provisional.held_sends
                if model_pick is None:
                    model_pick = provisional.model_pick
                display_name = provisional.name
                project_id = provisional.project_id
                extra_labels = dict(provisional.labels)
            else:
                launched_chat_id = recurring_chat_id if recurring_chat_id is not None else ChatId(str(AgentId()))
                display_name = self._mint_display_name_locked(
                    explicit_name, is_numbered_when_taken=recurring_chat_id is not None
                )

            # A seeded chat's id is its seed's; its first agent is a member of its own, like a
            # handoff's successor, with a fresh id and the membership labels. It goes on the
            # record before the provisional record changes phase, so a record that cannot be
            # written refuses the launch and leaves the chat as it was.
            launch_words = seed_first_message or message
            record_entry = (
                None
                if seed_record is None
                else self._name_seeded_member_locked(
                    seed_record,
                    account,
                    harness,
                    is_seed_carried_by_first_send=not launch_words
                    or (bool(seed_first_message) and is_slash_command(seed_first_message)),
                )
            )
            provisional = ProvisionalChat(
                chat_id=launched_chat_id,
                name=display_name,
                project_id=project_id,
                account_id=account.id if account is not None else "",
                message=message,
                labels=extra_labels,
                phase=ProvisionalChatPhase.CREATING,
                is_seeded=seed_record is not None,
                held_sends=carried_held_sends,
                model_pick=model_pick,
                kind=kind,
            )
            self._provisional_chats[launched_chat_id] = provisional
            fast_mode = self._fast_mode_for_launch_locked(launched_chat_id)
            autocompact = self._autocompact_for_launch_locked(launched_chat_id)
        agent_id = str(launched_chat_id) if record_entry is None else record_entry.agent_id
        recurrence = (
            None
            if recurring_chat_id is None
            else RecurrenceMembership(recurrence_id=recurrence_id_of_first_agent(recurring_chat_id), recurrence_seq=1)
        )
        membership_labels = (
            () if record_entry is None else (f"{CHAT_ID_LABEL_KEY}={launched_chat_id}", f"chat_seq={record_entry.seq}")
        )

        # Launching on an account makes it the most recently used one, which is what the
        # next launch picks. Set here rather than by the page so a chat started from the
        # rail's shortcut counts the same.
        #
        # Best-effort: it runs after the provisional chat is registered and outside the try
        # that converts AccountError above, so an account deleted in this window would
        # otherwise escape as a 500 before the creation thread starts -- leaving a provisional
        # record nothing ever pops, its name burned forever and every new socket replaying a
        # chat stuck at "creating".
        #
        # A recurring chat's create is a program's, not the user's choice of an account, so it records none.
        if account is not None and recurring_chat_id is None:
            _record_mru(account.id)
        account_args = _account_binding_args(
            harness, account.id if account is not None else "", self._get_agent_state_dir(agent_id)
        )
        role_templates = (*extra_role_templates, *launch_role_templates(fast_mode.launches_fast))

        # A seeded chat's first agent joins a conversation it cannot see: the seed is a segment
        # this app renders from a file, which no harness transcript holds, so its launch carries
        # that conversation ahead of the user's own words. The provisional record keeps the words
        # alone, so a retry after a failed create wraps them once. A launch with no words (the
        # sign-in's) leaves the conversation for the first send to carry. A room's words ride bare:
        # a room has no agent to need the context, and its page shows the seeded conversation as the
        # chat's earlier segment already (the multiplayer spec, section 7.3). The seed's own first message
        # goes the same way in the words' place; a slash command among either is not wrapped
        # (``seed_context_message``), and the seed's leaves the conversation pending on the record.
        launch_message = (
            launch_words
            if seed_record is None or not launch_words or harness is HarnessType.ROOM
            else seed_context_message(self._chat_files_root / launched_chat_id, launch_words)
        )

        # The id and the hook the launch was given belong to the words it brought, which follow a seed's
        # first message through the send path once the agent is up, the way a send held meanwhile does.
        words_after_first_message = (
            (
                HeldSend(
                    message_id=message_id or uuid4().hex,
                    text=message,
                    origin=HeldSendOrigin.CLIENT,
                    received_at=datetime.now(timezone.utc),
                ),
            )
            if seed_first_message and message
            else ()
        )
        first_message = (
            FirstMessage(
                text=launch_message,
                message_id=uuid4().hex if seed_first_message else (message_id or uuid4().hex),
                on_delivered=None if seed_first_message else on_message_delivered,
            )
            if launch_message
            and is_first_message_after_create(harness, model_pick is not None, fast_mode.launches_fast)
            else None
        )
        create_labels = [
            *membership_labels,
            autocompact.label,
            *(f"{key}={value}" for key, value in extra_labels.items()),
        ]
        cmd = _build_chat_create_command(
            self._mngr_binary,
            display_name,
            launched_chat_id,
            agent_id,
            primary_labels,
            harness,
            role_templates,
            project_id,
            account_args,
            initial_message="" if first_message is not None else launch_message,
            extra_labels=create_labels,
            create_template=create_template,
            recurrence=recurrence,
        )

        self._broadcast_provisional(provisional)
        if seed_first_message and is_first_try_of_seed_first_message:
            # The seed's first message is the user's own, so it moves a first-run chat's tree as a message the
            # chat took from them does (``first_run_tree.py``); the launch's own words are moved by their route.
            self.advance_first_run_tree(launched_chat_id, seed_first_message)

        # Mirror the labels the created mngr agent will carry (see
        # ``_build_chat_create_command``), so the pre-observe AgentStateItem below
        # renders exactly like the observed agent will.
        labels = created_chat_agent_labels(
            display_name,
            account.id if account is not None else "",
            _chat_project_label(primary_labels, project_id),
            create_labels,
            recurrence,
        )
        canonical_name = canonical_agent_name(display_name)
        with self._lock:
            self._creation_settled_by_chat[launched_chat_id] = _CreationSettlement()
        self._launch_creation_thread(
            launched_chat_id,
            agent_id,
            canonical_name,
            cmd,
            Path(work_dir),
            labels,
            harness,
            record_entry,
            model_pick,
            first_message,
            words_after_first_message,
            is_recurring=recurring_chat_id is not None,
        )

        return CreatedChat(chat_id=launched_chat_id, name=canonical_name, display_name=display_name)

    def _creation_target(
        self, kind: ChatKind, account_id: str, model_pick: ModelPick | None
    ) -> tuple[Account | None, HarnessType]:
        """What a create runs on: the account and its harness for an agent chat, no account and the room harness
        for a room. Raises ``AgentCreationError`` (and its account subclasses) for what cannot be resolved."""
        match kind:
            case ChatKind.ROOM:
                if account_id or model_pick is not None:
                    raise AgentCreationError("A room runs on no account and no model")
                return None, HarnessType.ROOM
            case ChatKind.AGENT:
                try:
                    account = resolve_binding(account_id)
                except NoAccountsError as e:
                    raise NoProviderAccountError("Connect an AI provider to start chatting.") from e
                except AccountSignedOutError as e:
                    raise SignedOutAccountError(
                        "The account this chat was going to start on was signed out. Choose a provider to start it on."
                    ) from e
                except (AccountError, BindingError) as e:
                    raise AgentCreationError(str(e), e.user_facing_message, is_routine=e.is_routine) from e
                harness = harness_for(account)
                assert harness is not None, "resolve_binding rejects an account whose lane is unknown"
                return account, harness
            case _ as unreachable:
                assert_never(unreachable)

    def wait_for_chat_creation(self, chat_id: ChatId, timeout: float | None) -> ChatCreationOutcome | None:
        """Wait for the ``mngr create`` behind ``create_chat`` to finish and say how it ended.

        None when it is still running at ``timeout`` (a ``timeout`` of None waits until it has finished), or when
        no create was ever started for ``chat_id`` here. A create that made no chat ends with the reason its
        thread left, whatever mngr lists: it lists an agent once it is provisioned, before the create has
        succeeded. One that made a chat this manager no longer lists (destroyed meanwhile) reads as a failure
        with no reason.
        """
        with self._lock:
            settlement = self._creation_settled_by_chat.get(chat_id)
        if settlement is None:
            return None
        if not settlement.settled.wait(timeout):
            with self._lock:
                self._creation_settled_by_chat.pop(chat_id, None)
            return None
        with self._lock:
            self._creation_settled_by_chat.pop(chat_id, None)
            # A seeded chat's agent has an id of its own, so the chat's agent is found by membership.
            is_listed = any(self._chat_id_of_agent_locked(agent_id) == chat_id for agent_id in self._agents)
        if settlement.error is not None:
            return ChatCreationOutcome(is_created=False, error=settlement.error)
        if not is_listed:
            return ChatCreationOutcome(is_created=False)
        return ChatCreationOutcome(is_created=True, is_first_message_delivered=settlement.is_first_message_delivered)

    def _launch_creation_thread(
        self,
        chat_id: ChatId,
        agent_id: str,
        agent_name: str,
        cmd: list[str],
        work_dir: Path,
        labels: dict[str, str],
        harness: HarnessType,
        record_entry: ChatAgentEntry | None = None,
        model_pick: ModelPick | None = None,
        first_message: FirstMessage | None = None,
        sends_after_first_message: tuple[HeldSend, ...] = (),
        is_recurring: bool = False,
    ) -> None:
        """Start a background thread to run agent creation."""
        self._creation_cg.start_new_thread(
            target=self._run_creation,
            args=(
                chat_id,
                agent_id,
                agent_name,
                cmd,
                work_dir,
                labels,
                harness,
                record_entry,
                model_pick,
                first_message,
                sends_after_first_message,
                is_recurring,
            ),
            name=f"create-{agent_id[:8]}",
            is_checked=False,
        )

    def _resolve_agent_work_dir(self, agent_id: str) -> str | None:
        """Resolve an agent's work directory. Must be called with lock held."""
        agent = self._agents.get(agent_id)
        if agent is not None and agent.work_dir is not None:
            return agent.work_dir
        if agent_id == self._own_agent_id and self._own_work_dir:
            return self._own_work_dir
        return None

    def _run_creation(
        self,
        chat_id: ChatId,
        agent_id: str,
        agent_name: str,
        cmd: list[str],
        work_dir: Path,
        labels: dict[str, str],
        harness: HarnessType,
        record_entry: ChatAgentEntry | None = None,
        model_pick: ModelPick | None = None,
        first_message: FirstMessage | None = None,
        sends_after_first_message: tuple[HeldSend, ...] = (),
        is_recurring: bool = False,
    ) -> None:
        """Run mngr create in the background and always settle the provisional chat.

        This thread is started with ``is_checked=False``, so an exception that escaped here would
        cost the chat's page its answer: it waits for the ``provisional_chat_completed`` broadcast.
        The create itself runs inside a single catch-all so that no matter what the subprocess or
        its callbacks throw, the provisional chat ends up either an agent or failed with a reason;
        the broadcast that says so is made in a ``finally``, so neither the settling that follows a created
        agent nor the removal of what a deleted chat's create left can cost the page its answer, or whoever
        waits on the create theirs. Once the agent exists the create HAS
        succeeded, so a settling step that fails is not reported as a failed create -- it is logged,
        with its traceback, by the thread that runs this.

        ``model_pick`` and ``first_message`` follow a successful create, in that order: the
        pick so the first turn runs on it, then the message the create was told to leave out.
        ``sends_after_first_message`` go next, ahead of the sends held while the create ran: the
        words a launch brought to a chat whose seed had a first message of its own to send first.
        ``record_entry`` is the agent's membership of a seeded chat, on the record since before
        the create (``create_chat``); a create that fails takes it back off, so the chat is
        seed-only again for the page's retry or its discard.

        ``is_recurring`` marks the create of a recurring chat's first agent (``new_recurrence``). When it fails
        no provisional chat is kept: the call that asked for it undoes it and answers its caller, who repeats the
        call, so the page has nothing to try again.
        """
        success = False
        error: str | None = None
        held_sends: tuple[HeldSend, ...] = ()
        output_tail = CreationOutputTail()
        # A seeded chat's agent that mngr provisioned before its create failed: destroyed below,
        # once the lock is released, since the withdrawn record no longer names it.
        half_made_agent_id: str | None = None
        is_abandoned = False
        # The name the chat was given while its create ran, which its agent takes once it exists.
        renamed_while_created: str | None = None
        # Another account chosen for the chat while its create ran, which the chat moves to once it exists.
        account_chosen_while_created: str | None = None
        # Taken now: forgetting a chat deleted while it is created drops the settlement, and whoever already waits
        # on it has still to be told.
        with self._lock:
            settlement = self._creation_settled_by_chat.get(chat_id)
        is_first_message_delivered = False

        try:
            success, error = self._run_create_command(agent_id, cmd, work_dir, output_tail, harness)
            if not success and not self._shutdown_event.is_set():
                # A stale venv is the one cause the workspace can fix on its own, so sync it and
                # try once more before the user sees the failure.
                _loguru_logger.warning("Chat {}: create failed ({}); syncing the venv and retrying", chat_id, error)
                self._sync_workspace_venv(work_dir)
                self._destroy_half_made_agent(chat_id, agent_id)
                output_tail = CreationOutputTail()
                success, error = self._run_create_command(agent_id, cmd, work_dir, output_tail, harness)

            with self._lock:
                is_abandoned = chat_id in self._abandoned_creates
                if success:
                    if not is_abandoned:
                        settled_provisional = self._provisional_chats.pop(chat_id, None)
                        if settled_provisional is not None:
                            held_sends = settled_provisional.held_sends
                            if settled_provisional.name != labels.get("display_name"):
                                renamed_while_created = settled_provisional.name
                            # The account and model chosen while it was created, which the chat runs on.
                            model_pick = settled_provisional.model_pick
                            if settled_provisional.account_id not in ("", account_id_of(harness, labels)):
                                account_chosen_while_created = settled_provisional.account_id
                        self._track_created_agent_locked(
                            AgentStateItem(
                                id=agent_id,
                                name=agent_name,
                                state="RUNNING",
                                labels=labels,
                                work_dir=str(work_dir),
                                harness=harness,
                            )
                        )
                else:
                    self._settle_failed_creation_locked(
                        chat_id, failure_notice(error, output_tail.text()), is_recurring, settlement
                    )
                    if record_entry is not None:
                        half_made_agent_id = self._withdraw_seeded_member_locked(chat_id, record_entry)
        except Exception as e:
            # Force-demote success: the happy path sets success=True before
            # constructing AgentStateItem, so if pydantic validation (or
            # anything else after the subprocess returned 0) raises, success
            # would still be True while _agents was never populated. That
            # would broadcast a contradictory provisional_chat_completed(success=
            # True, error="Unexpected ..."). The catch-all's contract is
            # "something unexpected happened, surface it as a clean
            # failure", so force success=False regardless of prior state.
            success = False
            error = f"Unexpected {type(e).__name__}: {e}"
            _loguru_logger.opt(exception=e).error("Unexpected error creating agent {}", agent_id)
            try:
                with self._lock:
                    is_abandoned = chat_id in self._abandoned_creates
                    self._settle_failed_creation_locked(chat_id, error, is_recurring, settlement)
                    if record_entry is not None:
                        half_made_agent_id = self._withdraw_seeded_member_locked(chat_id, record_entry)
            except (OSError, RuntimeError) as cleanup_exc:
                _loguru_logger.opt(exception=cleanup_exc).error("Failed to settle the provisional chat {}", agent_id)

        try:
            if half_made_agent_id is not None:
                self._discard_successor(chat_id, half_made_agent_id)
            if is_abandoned:
                abandoned_agent_id = agent_id if success else None
                success, error = False, None
                if settlement is not None:
                    settlement.error = _CHAT_DELETED_WHILE_CREATED_DETAIL
                self._finish_abandoned_create(chat_id, abandoned_agent_id)
            if success:
                self._ensure_activity_tracking(agent_id)
                self._ensure_model_tracking(agent_id)
                self._broadcast_chats_updated()
                if renamed_while_created is not None:
                    self._rename_created_chat(chat_id, renamed_while_created)
                sends_to_deliver = (*sends_after_first_message, *held_sends)
                if account_chosen_while_created is None:
                    is_first_message_delivered = self._settle_new_chat(
                        chat_id, agent_id, model_pick, first_message, sends_to_deliver
                    )
                else:
                    is_first_message_delivered = self._move_created_chat(
                        chat_id, agent_id, account_chosen_while_created, model_pick, first_message, sends_to_deliver
                    )
            elif is_recurring:
                # No provisional chat is kept, so the pages drop the chat as they drop a discarded one.
                error = None
            else:
                # The pages show what the record holds: the reason and the output behind it.
                failed = self.get_provisional_chat(chat_id)
                if failed is not None and failed.error is not None:
                    error = failed.error
        finally:
            if settlement is not None:
                settlement.is_first_message_delivered = is_first_message_delivered
                settlement.settled.set()
            self._broadcaster.broadcast_provisional_chat_completed(chat_id=chat_id, success=success, error=error)

    def _move_created_chat(
        self,
        chat_id: ChatId,
        agent_id: str,
        account_id: str,
        model_pick: ModelPick | None,
        first_message: FirstMessage | None,
        held_sends: tuple[HeldSend, ...],
    ) -> bool:
        """Move a just-created chat to the account chosen for it while it was created, carrying its messages: the
        first is the switch's own, and the rest are held for the agent it lands on. A switch that cannot start
        leaves the chat where it is, and its messages go to the agent it has, as if nothing had been chosen.
        Returns whether the first message was taken: by the switch, or by the agent the chat has."""
        sends = (
            *(
                (
                    HeldSend(
                        message_id=first_message.message_id,
                        text=first_message.text,
                        origin=HeldSendOrigin.CLIENT,
                        received_at=datetime.now(timezone.utc),
                    ),
                )
                if first_message is not None and first_message.text
                else ()
            ),
            *held_sends,
        )
        trigger = sends[0] if sends else None
        try:
            self.begin_switch(
                chat_id,
                account_id,
                trigger.text if trigger is not None else "",
                trigger.message_id if trigger is not None else uuid4().hex,
                trigger.origin if trigger is not None else HeldSendOrigin.CLIENT,
                model_pick,
            )
        except (HandoffError, ChatConvergingError) as e:
            _loguru_logger.warning("Chat {}: could not move it to account {} as it landed: {}", chat_id, account_id, e)
            return self._settle_new_chat(chat_id, agent_id, None, first_message, held_sends)
        # The switch carries the first message as its own confirming send, so it has landed as far as its sender
        # is concerned (a room's mentions act on it).
        if first_message is not None and first_message.text and first_message.on_delivered is not None:
            first_message.on_delivered(chat_id, first_message.message_id)
        for held in sends[1:]:
            self.hold_send(chat_id, held.message_id, held.text, held.origin)
        return True

    def set_launch_choice(self, chat_id: ChatId, account_id: str, model_pick: ModelPick | None) -> None:
        """Choose the account and model a chat with no agent yet runs on.

        Shown on the provisional record at once. A chat awaiting its launch is launched on them; one being
        created takes the model as it lands, and moves to another account then, as a switch would. Raises
        ``AgentCreationError`` for an account that cannot be bound, a chat that has an agent already, or a
        recurring chat, which starts as the call that creates it said.
        """
        try:
            resolve_binding(account_id)
        except (AccountError, BindingError) as e:
            raise AgentCreationError(str(e)) from e
        with self._lock:
            provisional = self._provisional_chats.get(chat_id)
            if provisional is None:
                raise AgentCreationError(f"Chat {chat_id} has an agent already, or none is being made for it")
            if self._recurring_chat_key_locked(chat_id) is not None:
                raise AgentCreationError(
                    f"Chat {chat_id} is a recurring chat being created; it starts on the account and model of "
                    "the call that creates it"
                )
            provisional = provisional.model_copy_update(
                to_update(provisional.field_ref().account_id, account_id),
                to_update(provisional.field_ref().model_pick, model_pick),
            )
            self._provisional_chats[chat_id] = provisional
        self._broadcast_provisional(provisional)

    def _rename_created_chat(self, chat_id: ChatId, display_name: str) -> None:
        """Give a just-created agent the name its chat was renamed to while the create ran. Logged rather than
        raised, like the rest of a landed create's settling: the chat runs either way."""
        with self._lock:
            self._title_override_by_chat[chat_id] = display_name
        try:
            self.rename_chat(chat_id, display_name)
        except AgentRenameError as e:
            _loguru_logger.warning("Chat {}: could not give its new agent the name {}: {}", chat_id, display_name, e)
            self.clear_automatic_title(chat_id)

    def _finish_abandoned_create(self, chat_id: ChatId, created_agent_id: str | None) -> None:
        """Tidy up after a create whose chat was deleted while it ran: destroy the agent it made, if it made
        one, and drop the chat's folder. Logged rather than raised: the chat is already gone from every page."""
        _loguru_logger.info("Chat {} was deleted while it was created; removing what the create made", chat_id)
        if created_agent_id is not None:
            self._discard_successor(chat_id, created_agent_id)
        with self._lock:
            self._abandoned_creates.discard(chat_id)
            try:
                self._delete_record_locked(chat_id)
            except ChatRecordError as e:
                _loguru_logger.warning("Chat {}: could not remove the folder of the deleted chat: {}", chat_id, e)

    def _run_create_command(
        self, agent_id: str, cmd: list[str], work_dir: Path, output_tail: CreationOutputTail, harness: HarnessType
    ) -> tuple[bool, str | None]:
        """Run one ``mngr create``; whether it succeeded, and why not when it did not."""
        _loguru_logger.info("mngr create: [cwd: {}] {}", work_dir, shlex.join(cmd))
        try:
            result = run_local_command_modern_version(
                command=cmd,
                cwd=work_dir,
                env=create_command_env(harness, os.environ),
                is_checked=False,
                trace_output=True,
                trace_on_line_callback=output_tail,
                shutdown_event=self._shutdown_event,
            )
        except (OSError, ConcurrencyGroupError) as e:
            _loguru_logger.opt(exception=e).error("Error creating agent {}", agent_id)
            return False, str(e)
        if result.returncode != 0:
            return False, f"mngr create exited with code {result.returncode}"
        return True, None

    def _sync_workspace_venv(self, work_dir: Path) -> None:
        """``uv sync --all-packages --frozen`` in the workspace; a failure is logged, and the retry runs regardless.

        ``--frozen``, so a lock another agent has left out of date with ``pyproject.toml`` is synced from as
        committed rather than rewritten under that agent's change.
        """
        try:
            result = run_local_command_modern_version(
                command=["uv", "sync", "--all-packages", "--frozen"],
                cwd=work_dir,
                is_checked=False,
                timeout=_VENV_SYNC_TIMEOUT_SECONDS,
                shutdown_event=self._shutdown_event,
            )
        except (OSError, ConcurrencyGroupError) as e:
            _loguru_logger.opt(exception=e).warning("uv sync --all-packages --frozen could not run")
            return
        if result.returncode != 0:
            _loguru_logger.warning(
                "uv sync --all-packages --frozen exited with code {}: {}",
                result.returncode,
                result.stderr.strip()[-500:],
            )

    def _destroy_half_made_agent(self, chat_id: ChatId, agent_id: str) -> None:
        """Destroy what a failed create left under ``agent_id``, so the retry can mint the id again.

        mngr tears down an agent that never signalled ready, but not one whose create failed later
        (provisioning, the first message), and it refuses a create whose id is still in use. When
        the failed create left nothing, mngr's ``destroy --force`` of the unknown id destroys nothing, says "No
        agents found to destroy", and exits 0.
        """
        try:
            self.destroy_agent_process(agent_id)
        except AgentDestroyError as e:
            _loguru_logger.debug("Chat {}: no half-made agent {} to destroy: {}", chat_id, agent_id, e)

    def _settle_new_chat(
        self,
        chat_id: ChatId,
        agent_id: str,
        model_pick: ModelPick | None,
        first_message: FirstMessage | None,
        held_sends: tuple[HeldSend, ...] = (),
    ) -> bool:
        """Put a just-created chat on its pick and hand it the message its create left out, then the sends held
        while it was created, in order. Returns whether that message landed; true when the create left none out.

        A pick the agent refuses is logged and the chat stays on its harness's default: a new
        chat has nothing to lose to a wrong model, unlike a handoff's successor, whose pick is
        what the user chose the switch by. With no pick, or a refused one, a chat that launches
        fast on a harness switched fast once it is up gets that switch here. The messages go
        through the send path a held send takes; a refusal is logged the same way, and only a
        first message that landed is told of. The first message goes as the launch made it; a
        held send carries the seeded conversation when the launch left it pending
        (``_kept_send_delivery``).
        """
        agent_info = self.get_agent_info_by_id(agent_id)
        capabilities = self._handoff_capabilities
        if agent_info is None or capabilities is None:
            if model_pick is not None or first_message is not None or held_sends:
                _loguru_logger.warning(
                    "Chat {}: agent {} is untracked, so its model pick and messages are dropped", chat_id, agent_id
                )
            return first_message is None
        is_picked = False
        if model_pick is not None:
            try:
                self.apply_model_pick(agent_info, model_pick)
                is_picked = True
            except ModelApplyError as e:
                _loguru_logger.warning("Chat {}: could not set model {}: {}", chat_id, model_pick.model_id, e)
        if not is_picked:
            self.apply_launch_fast_mode(chat_id, agent_info)
        if first_message is None:
            is_first_message_delivered = True
        else:
            is_first_message_delivered = deliver_held_send(
                self._held_send_delivery(),
                agent_info,
                HeldSend(
                    message_id=first_message.message_id,
                    text=first_message.text,
                    origin=HeldSendOrigin.CLIENT,
                    received_at=datetime.now(timezone.utc),
                ),
                chat_id,
            )
            if is_first_message_delivered and first_message.on_delivered is not None:
                first_message.on_delivered(chat_id, first_message.message_id)
        kept_send_delivery = self._kept_send_delivery(capabilities, chat_id)
        for held in held_sends:
            deliver_held_send(kept_send_delivery, agent_info, held, chat_id)
        return is_first_message_delivered

    def _settle_failed_creation_locked(
        self, chat_id: ChatId, error: str, is_recurring: bool, settlement: _CreationSettlement | None
    ) -> None:
        """Settle a chat whose create failed: the reason is left on the creation thread's ``settlement`` for whoever
        waits on the create, and the chat is kept as a failed provisional chat for its page, or, for a recurring
        chat's first create, dropped. Lock held."""
        if settlement is not None:
            settlement.error = error
        if is_recurring:
            self._provisional_chats.pop(chat_id, None)
        else:
            self._mark_creation_failed_locked(chat_id, error)

    def _mark_creation_failed_locked(self, chat_id: ChatId, error: str) -> None:
        """Keep the provisional chat, in the failed phase: its page shows the reason and can
        try again on the same account. Must be called with the lock held."""
        provisional = self._provisional_chats.get(chat_id)
        if provisional is None:
            return
        self._provisional_chats[chat_id] = provisional.model_copy_update(
            to_update(provisional.field_ref().phase, ProvisionalChatPhase.FAILED),
            to_update(provisional.field_ref().error, error),
        )

    def _forget_chat(self, chat_id: ChatId) -> None:
        """Drop every per-chat record of a chat whose agent is gone: presence, stamps, the
        auto-open ledger entry, the create's settled event."""
        self._oom_prioritizer.forget_chat(chat_id)
        self._message_stamps.forget(chat_id)
        self._reply_stamps.forget(chat_id)
        self._auto_open.forget(chat_id)
        self._suggestions.forget(chat_id)
        with self._lock:
            self._creation_settled_by_chat.pop(chat_id, None)
            self._background_tasks_by_chat.pop(chat_id, None)
            self._resent_sends_by_chat.pop(chat_id, None)
            # A destroyed chat neither waits on anyone nor is waited on: a room it asked would otherwise read as
            # working for good, and a destroyed room's own waits are nobody's.
            self._awaiting_by_chat.pop(chat_id, None)
            for waiting_chat_id, waiting in list(self._awaiting_by_chat.items()):
                self._set_awaiting_locked(
                    waiting_chat_id, tuple(awaited for awaited in waiting if awaited.chat_id != chat_id)
                )

    def _initial_discover(self) -> None:
        """Perform initial agent discovery and start per-agent tracking."""
        try:
            self._adopt_initial_listing(self._agent_lister())
        except (OSError, ValueError, RuntimeError, MngrError) as e:
            _loguru_logger.opt(exception=e).error("Initial agent discovery failed")
            with self._lock:
                self._has_initial_discovery_failed = True

    def _adopt_initial_listing(self, agents: Sequence[AgentInfo]) -> None:
        """Install the agents initial discovery found as the known agent list, open the upgrade main chat it may
        owe (``_open_main_chat_on_upgrade_locked``), and start per-agent tracking."""
        with self._lock:
            for agent_info in agents:
                agent_state = AgentStateItem(
                    id=agent_info.id,
                    name=agent_info.name,
                    state=agent_info.state,
                    labels=agent_info.labels,
                    work_dir=agent_info.work_dir,
                    harness=agent_info.harness,
                )
                self._agents[agent_info.id] = agent_state
            self._is_agent_list_known = True
            opened_main_chat = self._open_main_chat_on_upgrade_locked()
            settles = self._claim_calls_left_in_flight_locked()
            archivals = self._claim_keys_owing_archivals_locked()
            labels_by_chat_id = {
                self._chat_id_of_agent_locked(agent_info.id): agent_info.labels
                for agent_info in agents
                if not self._is_archived_member_locked(agent_info.id)
            }
        self._auto_open.seed_at_startup(labels_by_chat_id)
        if opened_main_chat is not None:
            self._publish_seeded_chat(opened_main_chat)
        self._start_settles(settles)
        self._start_archivals(archivals)

        for agent_info in agents:
            self._ensure_activity_tracking(agent_info.id)
            self._ensure_model_tracking(agent_info.id)
        # The app serves before this first read finishes, and a page that connected meanwhile was sent no chat
        # list (``_run_ws_broadcast_loop``): this push is its first.
        self._broadcast_chats_updated()

    def _refresh_agents(self) -> None:
        """Re-discover all agents and broadcast updates."""
        try:
            agents = discover_agents()
            new_agents: dict[str, AgentStateItem] = {}
            for agent_info in agents:
                new_agents[agent_info.id] = AgentStateItem(
                    id=agent_info.id,
                    name=agent_info.name,
                    state=agent_info.state,
                    labels=agent_info.labels,
                    work_dir=agent_info.work_dir,
                    harness=agent_info.harness,
                )

            with self._lock:
                old_ids = set(self._agents.keys())
                new_ids = set(new_agents.keys())
                self._agents = self._with_recent_renames_locked(new_agents)

            for agent_id in new_ids:
                self._ensure_activity_tracking(agent_id)
                self._ensure_model_tracking(agent_id)
            for agent_id in old_ids - new_ids:
                self._stop_activity_tracking(agent_id)
                self._stop_model_tracking(agent_id)

            self._broadcast_chats_updated()

        except (OSError, ValueError, RuntimeError, MngrError) as e:
            _loguru_logger.opt(exception=e).error("Agent refresh failed")

    def _start_follow(self) -> None:
        """Attach to the event file the ``agent-observer`` program writes.

        The observer is a supervised program of its own, started beside this one in no
        guaranteed order, so the follower does not require a writer to be up: it starts
        in the outage state, says so through :meth:`get_agent_events_status`, and seeds
        from the observer's opening snapshot once one holds the lock. An observer that
        dies later is restarted by supervisord and picked back up the same way, so the
        folded view freezes only for as long as the outage lasts.
        """
        follower = ObserveEventFollower(
            events_base_dir=self._host_dir,
            on_line=self._handle_observe_line,
            require_writer=False,
        )
        follower.start()
        with self._lock:
            self._follower = follower

    def get_agent_events_status(self) -> AgentEventsStatus:
        """Report whether agent lifecycle events are actually reaching this instance.

        This is the question a health probe must ask. Listing agents is not: the
        initial discovery succeeds just as well while the observer is down, and a
        follower that started cleanly has seen nothing until it folds a snapshot.
        """
        with self._lock:
            follower = self._follower
            has_received_event = self._has_received_lifecycle_event
        if follower is None:
            return AgentEventsStatus(
                is_stream_healthy=False, detail="The agent-lifecycle follower has not been started."
            )
        follower_failure = follower.failure_detail()
        if follower_failure is not None:
            return AgentEventsStatus(is_stream_healthy=False, detail=follower_failure)
        if not has_received_event:
            return AgentEventsStatus(
                is_stream_healthy=False,
                detail="Waiting for the first full-state snapshot from the workspace's agent observer.",
            )
        return AgentEventsStatus(
            is_stream_healthy=True,
            detail="Following the agent-lifecycle event stream written by the workspace's agent observer.",
        )

    def _handle_observe_line(self, line: str) -> None:
        """Parse and fold one complete line of the observer's event file."""
        stripped = line.strip()
        if not stripped:
            return
        event = parse_observe_event_line(stripped)
        if event is None:
            # The agents stream carries only AGENT_STATE / AGENTS_FULL_STATE /
            # AGENT_REMOVED; parse_observe_event_line returns None for empty lines
            # (filtered above) and for any other/forward-compatible type, which we
            # simply ignore. (Malformed JSON raises out of the parser.)
            return
        self._handle_observe_event(event)

    def _handle_observe_event(self, event: AgentStateEvent | FullAgentStateEvent | AgentRemovedEvent) -> None:
        """Fold one observe agents-stream event into the tracked agent view.

        ``AGENTS_FULL_STATE`` rebuilds the whole set, ``AGENT_STATE`` upserts one
        agent, and ``AGENT_REMOVED`` drops one. ``self._agents`` and
        ``self._match_by_agent_id`` are then rebuilt from the folded view -- now
        carrying each agent's real lifecycle ``state`` (``AgentDetails.state``)
        rather than a hardcoded literal -- while the before/after key diff starts
        and stops the per-agent tracking (activity, model choice, the resident
        watcher).
        """
        is_full_snapshot = isinstance(event, FullAgentStateEvent)
        with self._lock:
            self._has_received_lifecycle_event = True
            before_details = dict(self._agent_details_by_id)
            was_agent_list_known = self._is_agent_list_known
            match event:
                case FullAgentStateEvent():
                    self._agent_details_by_id = {str(agent.id): agent for agent in event.agents}
                case AgentStateEvent():
                    self._agent_details_by_id[str(event.agent.id)] = event.agent
                case AgentRemovedEvent():
                    self._agent_details_by_id.pop(str(event.agent_id), None)
            details_by_id = dict(self._agent_details_by_id)
            self._seen_alive_agent_ids = {
                agent_id for agent_id in self._seen_alive_agent_ids if agent_id in details_by_id
            } | {
                agent_id
                for agent_id, agent in details_by_id.items()
                if not is_lifecycle_dead(agent.state.value) and agent.state.value != UNKNOWN_LIFECYCLE_STATE
            }
            seen_alive_agent_ids = frozenset(self._seen_alive_agent_ids)
            listed_at = datetime.now(timezone.utc)

        before_ids = set(before_details)
        after_ids = set(details_by_id)
        added_agent_ids = after_ids - before_ids
        removed_agent_ids = before_ids - after_ids
        # Persisting agents whose lifecycle state changed (e.g. RUNNING -> STOPPED
        # when a process dies) need their activity indicator re-gated below.
        state_changed_ids = {
            agent_id
            for agent_id, agent in details_by_id.items()
            if agent_id in before_details and before_details[agent_id].state != agent.state
        }
        # Agents whose lifecycle TRANSITIONED into a positively-dead state this event --
        # a stop, an OOM shed, an idle shutdown. The archived members among them are evicted
        # below, on the transition alone, so a later read of their segment stays resident.
        newly_dead_ids = {
            agent_id
            for agent_id in state_changed_ids
            if is_lifecycle_dead(details_by_id[agent_id].state.value)
            and not is_lifecycle_dead(before_details[agent_id].state.value)
        }

        new_agents: dict[str, AgentStateItem] = {}
        new_matches: dict[str, AgentMatch] = {}
        for agent_id, agent in details_by_id.items():
            new_agents[agent_id] = AgentStateItem(
                id=agent_id,
                name=str(agent.name),
                state=listed_lifecycle_state(
                    agent.state.value, agent.create_time, agent_id in seen_alive_agent_ids, listed_at
                ),
                labels=dict(agent.labels),
                work_dir=str(agent.work_dir),
                harness=parse_harness(str(agent.type)),
            )
            new_matches[agent_id] = _build_agent_match(agent)

        with self._lock:
            # Rebuilding ``_agents`` wholesale drops the per-agent derived fields
            # (the observe payload carries neither ``activity_state`` nor
            # ``model_choice``). Re-apply the cached values via ``model_copy`` so the
            # broadcast below does not blank them for already-tracked agents; the
            # recompute passes just below then re-derive from current disk/lifecycle.
            for agent_id, agent_state in new_agents.items():
                updates: list[tuple[str, Any]] = []
                cached_state = self._activity_state_by_agent.get(agent_id)
                if cached_state is not None:
                    updates.append(to_update(agent_state.field_ref().activity_state, cached_state))
                previous_agent_state = self._agents.get(agent_id)
                if previous_agent_state is not None and previous_agent_state.is_turn_closing:
                    updates.append(to_update(agent_state.field_ref().is_turn_closing, True))
                if previous_agent_state is not None and previous_agent_state.running_tool_call is not None:
                    updates.append(
                        to_update(agent_state.field_ref().running_tool_call, previous_agent_state.running_tool_call)
                    )
                cached_choice = self._model_choice_by_agent.get(agent_id)
                if cached_choice is not None:
                    updates.append(to_update(agent_state.field_ref().model_choice, cached_choice))
                cached_usage = self._usage_by_agent.get(agent_id)
                if cached_usage is not None:
                    updates.append(to_update(agent_state.field_ref().usage, cached_usage))
                if previous_agent_state is not None and previous_agent_state.usage_totals is not None:
                    updates.append(to_update(agent_state.field_ref().usage_totals, previous_agent_state.usage_totals))
                cached_queued = self._queued_messages_by_agent.get(agent_id)
                if cached_queued:
                    updates.append(to_update(agent_state.field_ref().queued_messages, cached_queued))
                if updates:
                    new_agents[agent_id] = agent_state.model_copy_update(*updates)
            still_awaited: dict[str, _CreatedAgentAwaitingObserve] = {}
            let_go_agent_ids: list[str] = []
            for agent_id, created in self._created_unobserved_by_id.items():
                if agent_id in details_by_id:
                    continue
                counted = created.after_a_snapshot_without_it() if is_full_snapshot else created
                if counted.is_still_awaited:
                    still_awaited[agent_id] = counted
                else:
                    let_go_agent_ids.append(agent_id)
            self._created_unobserved_by_id = still_awaited
            for agent_id, created in self._created_unobserved_by_id.items():
                new_agents[agent_id] = self._agents.get(agent_id, created.agent)
            new_agents = self._with_recent_renames_locked(new_agents)
            # A dead reading held as UNKNOWN that is now listed dead (it outlived the hold) changes the lifecycle
            # the activity gate reads without any change in what the observer reports.
            previous_state_by_id = {agent_id: agent_state.state for agent_id, agent_state in self._agents.items()}
            # An agent the stream relists on another account was switched (a rebind keeps the agent): its usage
            # follows the new account (``_note_agent_relabeled`` does the same for a switch this app made).
            relabeled_agent_ids = [
                agent_id
                for agent_id, agent_state in new_agents.items()
                if agent_id in self._agents
                and agent_id not in added_agent_ids
                and account_id_of(agent_state.harness, agent_state.labels)
                != account_id_of(self._agents[agent_id].harness, self._agents[agent_id].labels)
            ]
            hold_ended_ids = {
                agent_id
                for agent_id, agent_state in new_agents.items()
                if is_lifecycle_dead(agent_state.state)
                and previous_state_by_id.get(agent_id) == UNKNOWN_LIFECYCLE_STATE
            }
            self._agents = new_agents
            self._match_by_agent_id = new_matches
            # Known only once the listing it came with is installed, so nothing reads the list as known while
            # it is still the one before.
            if is_full_snapshot:
                self._is_agent_list_known = True
            opened_main_chat = None if was_agent_list_known else self._open_main_chat_on_upgrade_locked()
            settles = () if was_agent_list_known else self._claim_calls_left_in_flight_locked()
            archivals = () if was_agent_list_known else self._claim_keys_owing_archivals_locked()

        for agent_id in added_agent_ids:
            added_agent_state = new_agents.get(agent_id)
            if added_agent_state is None:
                continue
            self._ensure_activity_tracking(agent_id)
            self._ensure_model_tracking(agent_id)

        for agent_id in relabeled_agent_ids:
            self._observe_usage_state(agent_id, broadcast_on_change=False)

        # A created agent the stream never reported had its trackers started by its create.
        for agent_id in let_go_agent_ids:
            self._stop_activity_tracking(agent_id)
            self._stop_model_tracking(agent_id)
            self._evict_removed_agent(agent_id)

        for agent_id in removed_agent_ids:
            self._stop_activity_tracking(agent_id)
            self._stop_model_tracking(agent_id)
            self._evict_removed_agent(agent_id)
            with self._lock:
                self._pending_permission_ids_by_agent.pop(agent_id, None)
                self._unrecorded_sends_by_agent.pop(agent_id, None)
                self._resend_locks_by_agent.pop(agent_id, None)
                self._stops_begun_by_agent.pop(agent_id, None)
                is_own_chat = not self._is_recorded_member_locked(agent_id)
            # An agent that is its own chat takes the chat's per-chat records with it; a
            # member of a recorded chat (its first agent included) leaves the chat standing.
            if is_own_chat:
                self._forget_chat(ChatId(agent_id))

        # The first listing seeds the reactor (what a workspace already had is judged against
        # the ledger); after that, every agent that appears is a candidate. Archived members
        # are neither: their chat is seeded or noted through its active agent.
        with self._lock:
            chat_id_by_agent_id = {
                agent_id: self._chat_id_of_agent_locked(agent_id)
                for agent_id in details_by_id
                if not self._is_archived_member_locked(agent_id)
            }
        if not was_agent_list_known:
            self._auto_open.seed_at_startup(
                {chat_id: dict(details_by_id[agent_id].labels) for agent_id, chat_id in chat_id_by_agent_id.items()}
            )
            if opened_main_chat is not None:
                self._publish_seeded_chat(opened_main_chat)
            self._start_settles(settles)
            self._start_archivals(archivals)
        else:
            for agent_id in added_agent_ids:
                added = details_by_id.get(agent_id)
                if added is not None and agent_id in chat_id_by_agent_id:
                    self._auto_open.note_appeared(chat_id_by_agent_id[agent_id], dict(added.labels))

        # Re-derive activity for persisting agents whose lifecycle state changed,
        # so a RUNNING -> STOPPED transition (e.g. a process dying) re-gates the
        # activity indicator through the unchanged activity gate --
        # otherwise a stopped agent would keep a stale "Thinking..." indicator.
        # Added agents were already recomputed via _ensure_activity_tracking above;
        # unchanged agents keep their re-applied cached state. broadcast_on_change
        # is False so the single broadcast below stays authoritative.
        with self._lock:
            recompute_ids = [
                agent_id
                for agent_id in state_changed_ids | hold_ended_ids
                if agent_id in self._activity_tracked_agents
            ]
        for agent_id in recompute_ids:
            self._recompute_activity_state(agent_id, broadcast_on_change=False)

        self._resend_sends_lost_with_exits(
            newly_dead_ids, {agent_id: details_by_id[agent_id].state.value for agent_id in newly_dead_ids}
        )

        # An archived member dying drops only its own transcript. A chat whose active agent died
        # is left to the release, which spares a chat whose stream is open: that stream is fed
        # only by the chat's watcher, and a reported death can be momentary.
        with self._lock:
            dead_archived_member_ids = [
                agent_id for agent_id in newly_dead_ids if self._is_archived_member_locked(agent_id)
            ]
        for agent_id in dead_archived_member_ids:
            self._evict_watcher(agent_id)

        self._stop_running_retired_members(event, details_by_id)
        if self._unviewed_transcript_release is not None:
            self._unviewed_transcript_release()

        self._broadcast_chats_updated()

        # Hand the OOM prioritizer the current mid-turn set. This is its only view
        # of a chat messaged outside the workspace UI (by mngr or another agent):
        # entering a running state is the observable consequence of such a message,
        # and it keeps a chat exempt from its staleness climb for the turn's
        # duration. After the broadcast so the UI update never waits on it.
        with self._lock:
            self._running_chat_ids = frozenset(
                chat_id_by_agent_id[agent_id]
                for agent_id, agent in new_agents.items()
                if agent.state in RUNNING_LIFECYCLE_STATES and agent_id in chat_id_by_agent_id
            )
        self._report_mid_turn_chats()

    def _stop_running_retired_members(
        self,
        event: AgentStateEvent | FullAgentStateEvent | AgentRemovedEvent,
        details_by_id: Mapping[str, AgentDetails],
    ) -> None:
        """Start a stop of each retired member the event reports running, which holds memory for a chat that has
        moved on (a handoff's stop that never landed, or one revived since).

        Every agent a full snapshot lists is checked, so a leak from before a restart is found, and otherwise the
        agent the event reports, so a stop that failed is tried again. UNKNOWN is no evidence of running. A secondary
        leaves it to the live chat.
        """
        if self._is_secondary:
            return
        match event:
            case FullAgentStateEvent():
                checked_ids = set(details_by_id)
            case AgentStateEvent():
                checked_ids = {str(event.agent.id)}
            case AgentRemovedEvent():
                return
        with self._lock:
            running_retired_ids = [
                agent_id
                for agent_id in sorted(checked_ids)
                if not is_lifecycle_dead(details_by_id[agent_id].state.value)
                and details_by_id[agent_id].state.value != UNKNOWN_LIFECYCLE_STATE
                and self._is_retired_member_locked(agent_id)
                and agent_id not in self._retired_stops_in_flight
            ]
            self._retired_stops_in_flight.update(running_retired_ids)
        for agent_id in running_retired_ids:
            self._creation_cg.start_new_thread(
                target=self._stop_running_retired_member,
                args=(agent_id,),
                name=f"stop-retired-{agent_id[:14]}",
                is_checked=False,
            )

    def _stop_running_retired_member(self, agent_id: str) -> None:
        """Stop a retired chat member the observe stream reports running; a failure is logged, and the next report
        of it running tries again."""
        try:
            agent_info = self.get_agent_info_by_id(agent_id)
            if agent_info is None:
                return
            _loguru_logger.info(
                "Stopping agent {}: its chat has moved on from it, but it is still running", agent_info.name
            )
            self.stop_agent_process(agent_info)
        except (AgentStopError, OSError) as e:
            _loguru_logger.warning("Could not stop retired agent {}: {}", agent_id, e)
        finally:
            with self._lock:
                self._retired_stops_in_flight.discard(agent_id)

    def _report_mid_turn_chats(self) -> None:
        """Tell the OOM prioritizer which chats are mid-turn: those running a turn, and those waiting on one of the
        harness's own background tasks, which a shed of the agent's process would end unreported. A chat waiting only
        on ``run_in_background`` commands ages as an idle one does: the command outlives a shed, and its report
        revives the chat."""
        with self._lock:
            mid_turn_ids = self._running_chat_ids | {
                chat_id
                for chat_id, tasks in self._background_tasks_by_chat.items()
                if any(task.source is TaskSource.HARNESS for task in tasks)
            }
        self._oom_prioritizer.record_running_chats(mid_turn_ids)

    def _evict_removed_agent(self, agent_id: str) -> None:
        """Drop what a removed agent held resident: the whole chat's transcripts when it was the
        chat's active agent, else its own alone (an archived member going leaves the chat, and
        the watcher a user may be viewing, standing).

        The whole chat goes because the release cannot drop it later: a chat whose active agent
        is no longer tracked never reads as stopped. Its open streams are ended too, since nothing
        feeds them once its watcher is gone: the chat page reconnects, and resyncs once the agent is
        listed again (a removal can be a listing's momentary omission)."""
        with self._lock:
            chat = self._resolve_chat_locked(self._chat_id_of_agent_locked(agent_id))
        is_active_agent = chat is not None and chat.active_agent_id == agent_id
        member_ids = chat.member_agent_ids if chat is not None and is_active_agent else (agent_id,)
        for member_id in member_ids:
            self._evict_watcher(member_id)
        if chat is not None and is_active_agent and self._chat_stream_ender is not None:
            self._chat_stream_ender(str(chat.chat_id))

    def _is_active_marker_present(self, agent_id: str, tracker: HarnessActivityTracker | None) -> bool:
        """Whether the agent's turn-in-flight marker is on disk and names a turn its tracker still reads as
        running; a file read that then takes the lock, so call it outside the lock.

        The tracker declares which file that is; an agent with no tracker reads False and the lifecycle
        state stands alone.
        """
        if tracker is None:
            return False
        try:
            marked_turn_id = (self._get_agent_state_dir(agent_id) / tracker.active_marker_filename).read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return False
        with self._lock:
            return tracker.is_marked_turn_open(marked_turn_id.strip())

    def _get_agent_state_dir(self, agent_id: str) -> Path:
        """Return the per-agent state directory under the local mngr host dir.

        Mirrors ``server._find_active_agent`` so the readiness-hook marker files and
        the activity tracker agree on the same path.
        """
        return agent_state_dir(self._host_dir, agent_id)

    def _ensure_activity_tracking(self, agent_id: str) -> None:
        """Start activity tracking for ``agent_id`` if its local state dir exists.

        Skips agents whose state directory is not present on this host -- those
        are tracked on a remote host and have no local transcript to watch.
        Idempotent: a second call does not duplicate work. The cached activity
        state is re-applied to ``_agents`` on every call, which matters because
        the lifecycle handlers (``_handle_observe_event``, ``_refresh_agents``)
        rebuild ``_agents`` entries from raw observe data with
        ``activity_state=None`` and rely on this method (for newly-added agents)
        or on ``_handle_observe_event``'s own cached-state re-application (for
        agents that persist across events) to repopulate it.
        """
        state_dir = self._get_agent_state_dir(agent_id)
        if not state_dir.exists():
            return
        with self._lock:
            self._activity_tracked_agents.add(agent_id)
            agent_state = self._agents.get(agent_id)
            # The create path calls this before the observe stream has reported the agent, so
            # the harness can be the DEFAULT guess; the tracker and session below both heal on
            # the next call once the real harness is known.
            harness = agent_state.harness if agent_state is not None else DEFAULT_HARNESS
            # Every harness -- codex included -- builds its transcript-derived tracker here, from
            # the agent's harness. codex's dot is its tracker's turn latch and mngr's ``active``
            # marker; its ledger (inside the session below) owns only the queue + message-lifecycle chips.
            tracker = self._activity_tracker_by_agent.get(agent_id)
            if tracker is None or type(tracker) is not get_harness_spec(harness).tracker_class:
                self._activity_tracker_by_agent[agent_id] = build_tracker(harness)
        session = self._get_or_heal_session(agent_id, harness)
        # Bring up whatever live backend the harness needs (codex's app-server connection;
        # antigravity's background model-list fetch; a no-op for the other file harnesses).
        # Blocking I/O, so outside the lock; idempotent, so the observe tick re-invoking it is
        # the self-healing retry path.
        session.ensure_live()
        self._recompute_activity_state(agent_id, broadcast_on_change=False)

    def _stop_activity_tracking(self, agent_id: str) -> None:
        """Stop activity tracking and clear cached activity + queued state.

        The session is QUIESCED (its live backend reaped), not destroyed: a transient
        discovery blip must not lose the Sending records an in-flight send is holding --
        the same lifetime the watcher registry has (``ChatAppState.watchers`` is
        never popped either). Terminal teardown happens in :meth:`stop`.
        """
        with self._lock:
            session = self._session_by_agent.get(agent_id)
            self._activity_tracked_agents.discard(agent_id)
            self._activity_tracker_by_agent.pop(agent_id, None)
            self._activity_state_by_agent.pop(agent_id, None)
            self._queued_messages_by_agent.pop(agent_id, None)
            self._queue_idle_handler_by_agent.pop(agent_id, None)
            self._queue_busy_handler_by_agent.pop(agent_id, None)
            self._compaction_pending_by_agent.pop(agent_id, None)
            self._compaction_cause_by_agent.pop(agent_id, None)
            self._compaction_cause_seen_at_by_agent.pop(agent_id, None)
            self._logged_stale_compacting_marker_by_agent.pop(agent_id, None)
            self._sweep_started_at_by_agent.pop(agent_id, None)
            self._compaction_finished_at_by_agent.pop(agent_id, None)
            self._interrupted_agent_ids.discard(agent_id)
        # Reap the live backend outside the lock (codex's join blocks on its reader thread);
        # idempotent, and a re-track rebuilds it via ensure_live.
        if session is not None:
            session.on_lifecycle_dead()

    def _build_session(self, agent_id: str, harness: HarnessType) -> AgentHarnessSession:
        """Build the harness session for one agent, binding every capability it may need.

        The one place session dependencies are assembled: registry dispatch, the send/notify
        callbacks, and the codex connection fan-outs all bind here, so the session modules
        never import the registry or the manager.
        """
        state_dir = self._get_agent_state_dir(agent_id)
        spec = get_harness_spec(harness)
        deps = SessionDeps(
            harness=harness,
            state_dir=state_dir,
            send_to_harness=lambda text, is_resent_when_unsure: self._send_to_harness(
                agent_id, harness, text, is_resent_when_unsure
            ),
            notify_agents_changed=self._broadcast_chats_updated,
            is_harness_starting_up=lambda: is_harness_starting_up(
                state_dir, spec.startup_ready_marker, spec.process_started_marker_filename
            ),
            is_tracked=lambda: self.is_activity_tracked(agent_id),
            on_queue_snapshot=lambda snapshot: self.update_queued_messages(agent_id, snapshot),
            on_user_turn=lambda event: self._broadcast_codex_user_turn(agent_id, event),
            recompute_activity=lambda: self._recompute_activity_state(agent_id, broadcast_on_change=True),
            clear_queue_state=lambda: self._clear_queue_state(agent_id),
            catalog_options=lambda: get_catalog(harness).options,
            build_interrupter=build_interrupt_to_composer,
            build_shoulder_tap=build_shoulder_tap,
            model_state_path=get_model_state_path(harness, state_dir),
            read_lifecycle_state=lambda: self.lifecycle_state_of(agent_id),
            press_key_reporting_failure=lambda key: self.press_key_reporting_failure(AgentId(agent_id), key),
        )
        return spec.session_class.build(deps)

    def get_or_create_session(self, agent_info: AgentInfo) -> AgentHarnessSession:
        """The agent's live harness session, built on first touch (the endpoint entry point).

        Idempotent and cheap (a build does no I/O; liveness is ``ensure_live``'s job), so a
        request landing before the observe tick starts tracking still gets a working session.
        """
        return self._get_or_heal_session(agent_info.id, agent_info.harness)

    def _get_or_heal_session(self, agent_id: str, harness: HarnessType) -> AgentHarnessSession:
        """The ONE insertion point into ``_session_by_agent``, self-healing on harness.

        Tracking can start before the observe stream has told us an agent's harness (the
        create path calls it immediately), in which case the session is built for the
        DEFAULT harness. The old per-request ``agent_info.harness`` dispatch healed that on
        the next endpoint touch; this preserves that property -- a cached session built for
        the wrong harness is replaced the first time a caller shows up knowing the real one.
        """
        with self._lock:
            existing = self._session_by_agent.get(agent_id)
            if existing is not None and existing.harness == harness:
                return existing
            session = self._build_session(agent_id, harness)
            self._session_by_agent[agent_id] = session
        # A mismatched predecessor is torn down outside the lock (codex join blocks).
        if existing is not None:
            existing.close()
        return session

    def is_activity_tracked(self, agent_id: str) -> bool:
        """Whether activity tracking is live for ``agent_id`` (sessions gate connects on it)."""
        with self._lock:
            return agent_id in self._activity_tracked_agents

    def _clear_queue_state(self, agent_id: str) -> None:
        """Drop an agent's cached queue chips (its ephemeral queue died with its daemon).

        Broadcasts the emptied state only when it actually changed; the caller's own activity
        broadcast (if any) then carries the same cleared snapshot.
        """
        with self._lock:
            if agent_id not in self._activity_tracked_agents:
                return
            agent_state = self._agents.get(agent_id)
            if agent_state is None or not agent_state.queued_messages:
                self._queued_messages_by_agent[agent_id] = ()
                return
            self._queued_messages_by_agent[agent_id] = ()
            self._agents[agent_id] = agent_state.model_copy_update(
                to_update(agent_state.field_ref().queued_messages, ())
            )
        self._broadcast_chats_updated()

    def set_transcript_broadcaster(self, broadcaster: Callable[[str, list[dict[str, Any]]], None]) -> None:
        """Wire the transcript-event fan-out (the composition root calls this once).

        The manager is built before the event-queue fan-out exists, so the codex ledger's live
        user-turn broadcast is injected here rather than at ``build``. A codex agent's ledger emits
        each committed user-turn through :meth:`_broadcast_codex_user_turn`, which routes to this.
        Keyed by agent id: it streams to the chat whose transcript holds the agent."""
        self._transcript_broadcaster = broadcaster

    def set_switch_publisher(self, publisher: Callable[[ChatId, int, Callable[[], object]], None]) -> None:
        """Wire the publishing of a switch (the composition root calls this once): given the chat, the retiring
        agent's seq and the append of the successor to the record, it runs the append and streams the chat's
        transcript from the switch on."""
        self._switch_publisher = publisher

    def set_watcher_eviction_callback(self, callback: Callable[[str], None]) -> None:
        """Wire transcript eviction (the composition root calls this once).

        Invoked, per agent, with everything resident for that agent to drop -- its watcher or
        its archived segment's loader -- when an agent is removed (destroyed; the whole chat's
        members when it was the chat's active agent) or an archived member dies. A chat whose
        active agent dies is released by ``set_unviewed_transcript_release``'s callback
        instead, which spares a chat someone is streaming."""
        self._watcher_eviction_callback = callback

    def set_unviewed_transcript_release(self, callback: Callable[[], None]) -> None:
        """Wire the release of stopped chats' transcripts nobody is streaming (the composition root calls this once).

        Invoked after every observe event, which releases a chat whose active agent died unless it
        is being streamed; the server runs the same release when a chat's stream closes, which
        drops a streamed chat once its last stream goes. Level-triggered, so a stopped chat that a
        read rebuilds after its stop is dropped too."""
        self._unviewed_transcript_release = callback

    def set_session_watcher_check(self, callback: Callable[[str], bool]) -> None:
        """Wire the check for whether an agent has a session watcher (the composition root calls this once)."""
        self._session_watcher_check = callback

    def _has_session_watcher(self, agent_id: str) -> bool:
        callback = self._session_watcher_check
        return callback is not None and callback(agent_id)

    def set_chat_stream_ender(self, callback: Callable[[str], None]) -> None:
        """Wire the ending of a chat's open streams (the composition root calls this once).

        Invoked with a chat id when the chat's active agent is removed, since the removal drops
        the watcher that fed those streams."""
        self._chat_stream_ender = callback

    def _evict_watcher(self, agent_id: str) -> None:
        callback = self._watcher_eviction_callback
        if callback is not None:
            callback(agent_id)

    def _broadcast_codex_user_turn(self, agent_id: str, event: dict[str, Any]) -> None:
        """Broadcast one ledger-owned committed user-turn to the agent's transcript stream.

        Fired from the ledger (its reader thread, or a send/interrupt request thread) after it has
        removed the message's chip -- the A3b ordered handoff. A no-op when no broadcaster is wired
        (tests) so the ledger stays independently testable."""
        if self._transcript_broadcaster is None:
            return
        # The successor a switch is still making is streamed from its switch on, from its transcript: noting the
        # turn would keep the transcript's copy off the stream.
        if self.transcript_chat_of_agent(agent_id) is None:
            return
        # Recorded BEFORE the broadcast, so the file watcher's conditional suppression
        # (codex/watcher._filter_broadcast) can never race a turn the ledger is
        # mid-broadcasting into a duplicate.
        note_live_user_turn(agent_id, str(event.get("event_id", "")))
        # Every event on the wire names its agent; the ledger's copy bypasses the store's stamp.
        self._transcript_broadcaster(agent_id, [{**event, "agent_id": agent_id}])

    def _model_options_for(self, agent_state: AgentStateItem) -> tuple[ModelOption, ...]:
        """The option set an agent's live identity matches against (chip-match + switch-validation).

        The session answers: the static harness catalog for file harnesses, the models the agent's
        account last listed for antigravity (see ``AntigravityHarnessSession.switch_options``), the
        ONE reconciled per-agent set for codex (seeded on connect, refreshed by each picker-open,
        falling back to the persisted sidecar -- see ``CodexHarnessSession.switch_options``), and for
        grok the model list its agent's grok caches. Never holds ``_lock`` while asking (a codex
        fallback reads the sidecar off disk, and grok reads its model list), so callers must not
        invoke it while holding the lock. No session yet falls back to the static catalog.
        """
        with self._lock:
            session = self._session_by_agent.get(agent_state.id)
        if session is None:
            return get_catalog(agent_state.harness).options
        return session.switch_options()

    def register_queue_idle_handler(self, agent_id: str, handler: Callable[[], list[dict[str, Any]]]) -> None:
        """Register the agent watcher's idle queue backstop.

        Called once when the watcher is created. ``_recompute_activity_state`` invokes it
        on every recompute that finds the agent IDLE with something queued, not only on the
        working->IDLE transition: the handler applies the harness queue populator's idle
        backstop and returns the resulting snapshot, which the same broadcast that carries
        the IDLE state also carries.
        """
        with self._lock:
            self._queue_idle_handler_by_agent[agent_id] = handler

    def register_main_session_filter(
        self, agent_id: str, is_main_session_event: Callable[[dict[str, Any]], bool]
    ) -> None:
        """Register the agent watcher's test for an event of the agent's own conversation, rather than a subagent's.

        Called once when the watcher is created. The activity tracker folds only the events it accepts; an agent with
        none registered has every event folded.
        """
        with self._lock:
            self._main_session_filter_by_agent[agent_id] = is_main_session_event

    def unregister_watcher_callbacks(self, agent_id: str) -> None:
        """Release the bound methods that keep a removed watcher and its transcript alive."""
        with self._lock:
            self._main_session_filter_by_agent.pop(agent_id, None)
            self._queue_idle_handler_by_agent.pop(agent_id, None)
            self._queue_busy_handler_by_agent.pop(agent_id, None)

    def register_queue_busy_handler(self, agent_id: str, handler: Callable[[], list[dict[str, Any]] | None]) -> None:
        """Register the agent watcher's IDLE->working counterpart of the queue backstop.

        Called once when the watcher is created. On an IDLE->working transition with something
        queued, ``_recompute_activity_state`` invokes it: the handler undoes the idle backstop's
        marks and returns the resulting snapshot (None when its harness keeps no marks), which
        is folded in the same way the idle handler's is.
        """
        with self._lock:
            self._queue_busy_handler_by_agent[agent_id] = handler

    def update_queued_messages(self, agent_id: str, snapshot: list[dict[str, Any]]) -> None:
        """Cache and broadcast a fresh queued-message snapshot from the agent's watcher.

        The full snapshot replaces the cached one wholesale (the frontend does the
        same). No-op for an agent that is no longer tracked (a callback racing with
        destruction). Only broadcasts when the snapshot actually changed.

        A replayed snapshot can arrive with no recompute ever following it (e.g. a
        priming replay for a stopped agent, whose lifecycle never changes again),
        so the level-triggered idle sweep is run here, after caching and BEFORE the
        broadcast: an idle agent's snapshot goes through its idle handler (which
        drops stale entries, or for Claude shows them as being sent until the
        delivery grace runs out) and the single broadcast below carries the
        post-sweep state. A live mid-turn agent derives non-IDLE (its transcript
        signals are seeded before the watcher starts) and the snapshot stands.
        """
        queued = tuple(_queued_message_state(entry) for entry in snapshot)
        with self._lock:
            if agent_id not in self._activity_tracked_agents:
                return
            agent_state = self._agents.get(agent_id)
            if agent_state is None:
                return
            if self._queued_messages_by_agent.get(agent_id, ()) == queued and agent_state.queued_messages == queued:
                return
            self._queued_messages_by_agent[agent_id] = queued
            self._agents[agent_id] = agent_state.model_copy_update(
                to_update(agent_state.field_ref().queued_messages, queued)
            )
        # Evaluate the level-triggered idle sweep before this snapshot is ever rendered:
        # a replayed snapshot can arrive with no later recompute trigger (the event
        # fan-out runs strictly before the snapshot push, and a permanently-dead agent
        # never re-enters the observe delta), so a dead generation's orphans would
        # otherwise broadcast and stick. ``broadcast_on_change=False`` keeps the single
        # broadcast below authoritative -- it carries the post-sweep state.
        self._recompute_activity_state(agent_id, broadcast_on_change=False)
        self._broadcast_chats_updated()

    def _ensure_model_tracking(self, agent_id: str) -> None:
        """Derive the agent's current model choice, without broadcasting.

        The live read is harness-neutral -- the shared reader over the harness's
        registered ``model_state.json`` -- so there is nothing to build per agent.
        Later recomputes are driven by the ONE shared model-state :class:`AgentFilePoller`
        (started in ``start``), which re-lists every agent's state-file path from
        ground truth each pass; nothing per-agent is installed here. Idempotent.
        """
        self._recompute_model_choice(agent_id, broadcast_on_change=False)
        self._observe_usage_state(agent_id, broadcast_on_change=False)
        # A newly tracked agent may be a chat's new live agent: its totals are counted on the next poller pass.
        with self._lock:
            self._usage_totals_stale_agents.add(agent_id)

    def _stop_model_tracking(self, agent_id: str) -> None:
        """Clear the cached model choice and usage for an agent (the pollers drop their own
        stamps when the agent leaves ``_agents``)."""
        with self._lock:
            self._model_choice_by_agent.pop(agent_id, None)
            self._usage_file_by_agent.pop(agent_id, None)
            self._billing_by_agent.pop(agent_id, None)
            self._billing_account_by_agent.pop(agent_id, None)
            self._account_switch_by_agent.pop(agent_id, None)
            self._cost_history_by_agent.pop(agent_id, None)
            self._session_cost_by_agent.pop(agent_id, None)
            self._usage_by_agent.pop(agent_id, None)
            self._usage_ledger_by_agent.pop(agent_id, None)
            self._usage_totals_stale_agents.discard(agent_id)
            self._seeded_helpers_by_agent.pop(agent_id, None)
            # An agent with no account label kept its limits under its own key; an account's outlive its agents.
            self._account_limits_by_key.pop(_own_limits_key(agent_id), None)

    def _list_model_state_paths(self) -> dict[str, Path]:
        """Every tracked agent's model-state file path, resolved from current ground truth.

        The shared poller calls this each pass, so an agent whose harness heals after
        first sight (the create path tracks before observe reports it) is polled at its
        real path from the next pass on -- nothing bakes a guessed path in.
        """
        with self._lock:
            return {
                agent_id: get_model_state_path(agent.harness, self._get_agent_state_dir(agent_id))
                for agent_id, agent in self._agents.items()
            }

    def _on_model_state_changed(self, agent_id: str) -> None:
        """One agent's model-state file changed: re-derive and broadcast on change.

        Runs on the poller thread. Safe for spurious calls (an agent that just left
        ``_agents`` or a content-identical rewrite): the recompute no-ops for unknown
        agents and suppresses unchanged broadcasts.
        """
        self._recompute_model_choice(agent_id, broadcast_on_change=True)

    def _list_usage_state_paths(self) -> dict[str, Path]:
        """Every tracked agent's usage-state file path, resolved from current ground truth like the model state's."""
        with self._lock:
            return {
                agent_id: get_usage_state_path(agent.harness, self._get_agent_state_dir(agent_id))
                for agent_id, agent in self._agents.items()
            }

    def _on_usage_state_changed(self, agent_id: str) -> None:
        """One agent's usage-state file changed: fold the reading in and broadcast on change (poller thread)."""
        self._observe_usage_state(agent_id, broadcast_on_change=True)

    def _usage_account_key_locked(self, agent_id: str, agent_state: AgentStateItem) -> str:
        """Whose plan limits the agent's figures are: its account's, or its own for an agent with no account label."""
        account_id = account_id_of(agent_state.harness, agent_state.labels)
        return f"account:{account_id}" if account_id is not None else _own_limits_key(agent_id)

    def _observe_usage_state(self, agent_id: str, *, broadcast_on_change: bool) -> None:
        """Read the agent's ``usage_state.json`` and re-derive what its chat, and its account's other chats, show.

        The disk read stays outside the lock. The file's plan limits go to the agent's ACCOUNT, stamped
        with when the harness learned them (the file's ``observed_at``, else its mtime): a fresher reading from any of the
        account's agents updates every chat on it, and an older one changes nothing. A reading learned before the
        agent moved to its current account (its account span's start) is the old account's and is not recorded for
        the new one. A missing or unreadable file clears the agent's own figures, so its meter hides.
        """
        with self._lock:
            agent_state = self._agents.get(agent_id)
        if agent_state is None:
            return
        path = get_usage_state_path(agent_state.harness, self._get_agent_state_dir(agent_id))
        usage_state = read_usage_state(path)
        history_path = path.with_name(COST_BASELINE_NAME)
        # The session's running cost, counted by its rises: a drop (a restart that restored an older saved cost, or
        # none) is a reset rather than a new session's whole cost.
        with self._lock:
            counted_before = self._session_cost_by_agent.get(agent_id)
        if counted_before is None:
            counted_before = read_session_cost_counter(history_path)
        counted = count_session_cost(counted_before, usage_state.session_cost_usd if usage_state is not None else None)
        # Re-read when the agent's account changed: switching a chat's account keeps its agent.
        account_id = account_id_of(agent_state.harness, agent_state.labels)
        with self._lock:
            is_billing_known = (
                agent_id in self._billing_account_by_agent and self._billing_account_by_agent[agent_id] == account_id
            )
        if not is_billing_known:
            billing = billing_of_account(account_id, agent_state.harness) if account_id is not None else None
            history = self._cost_history_on_account(agent_id, path, account_id, counted_before, counted)
            with self._lock:
                self._billing_by_agent[agent_id] = billing
                self._billing_account_by_agent[agent_id] = account_id
                self._cost_history_by_agent[agent_id] = history
        if counted is not None and counted != counted_before:
            with self._lock:
                self._session_cost_by_agent[agent_id] = counted
                history_now = self._cost_history_by_agent.get(agent_id, ())
            self._save_cost_history(agent_id, history_path, history_now, counted)
        # When the harness learned the figures: the time it wrote into the file (codex: when it made the
        # report), else the file's mtime.
        if usage_state is not None and usage_state.observed_at is not None:
            learned_at = usage_state.observed_at
        else:
            try:
                learned_at = path.stat().st_mtime
            except OSError:
                learned_at = time.time()
        with self._lock:
            agent_state = self._agents.get(agent_id)
            if agent_state is None:
                return
            if usage_state is None:
                self._usage_file_by_agent.pop(agent_id, None)
                is_account_changed = False
            else:
                self._usage_file_by_agent[agent_id] = usage_state
                key = self._usage_account_key_locked(agent_id, agent_state)
                account = self._account_limits_by_key.setdefault(key, AccountLimits())
                # A reading learned before the agent moved to its current account is the old account's (the file
                # still holds it after a relabel until the harness next writes): it says nothing of this one.
                span = self._current_cost_baseline_locked(agent_id)
                is_on_current_account = span is None or span.started_at is None or learned_at >= span.started_at
                is_account_changed = is_on_current_account and account.observe(usage_state.limits, learned_at)
            is_changed = self._apply_usage_locked(agent_id)
            # The session's running cost moved, or the account did: the chat's per-account costs follow, recounted
            # on the usage poller's next pass.
            if agent_id in self._usage_ledger_by_agent:
                self._usage_totals_stale_agents.add(agent_id)
            if is_account_changed:
                key = self._usage_account_key_locked(agent_id, agent_state)
                for other_id, other in list(self._agents.items()):
                    if other_id != agent_id and self._usage_account_key_locked(other_id, other) == key:
                        is_changed = self._apply_usage_locked(other_id) or is_changed
        # Pushed once at the end of the poller's pass, with whatever else it moved (``_flush_usage_broadcast``).
        if is_changed and broadcast_on_change:
            self._schedule_usage_broadcast()

    def _schedule_usage_broadcast(self) -> None:
        """Mark the chat list for a push: the usage poller's next pass sends it (``_flush_usage_broadcast``).

        Replies stream in many small batches, and a chat's first read folds its whole backlog in on whichever thread
        opened it; one push per poller pass covers them all, from a thread that runs anyway.
        """
        with self._lock:
            self._is_usage_broadcast_pending = True

    def _flush_usage_broadcast(self) -> None:
        """After each usage poller pass: recount the running totals of the chats whose live agent's replies moved
        since the last pass, then push the chat list once if usage moved since the last push."""
        with self._lock:
            stale_agent_ids, self._usage_totals_stale_agents = self._usage_totals_stale_agents, set()
        moved_agent_ids: list[str] = []
        failed_agent_ids: list[str] = []
        for agent_id in sorted(stale_agent_ids):
            # One chat whose recount fails (a transcript that cannot be read) is logged and recounted on the next
            # pass; it stops neither the other chats' recounts nor the push.
            is_recounted = call_guarded(
                lambda agent_id=agent_id: self._recount_usage_totals(agent_id, moved_agent_ids),
                f"usage-state-poll: recounting the usage totals of agent {agent_id} failed",
            )
            if not is_recounted:
                failed_agent_ids.append(agent_id)
        with self._lock:
            self._usage_totals_stale_agents.update(failed_agent_ids)
            is_pending = self._is_usage_broadcast_pending or bool(moved_agent_ids)
            self._is_usage_broadcast_pending = False
        if is_pending:
            self._broadcast_chats_updated()

    def _recount_usage_totals(self, agent_id: str, moved_agent_ids: list[str]) -> None:
        """Recount the running usage totals of the chat ``agent_id`` is the live agent of, noting it when they moved."""
        if self._refresh_usage_totals(agent_id):
            moved_agent_ids.append(agent_id)

    def register_segment_events_loader(
        self,
        loader: Callable[[ChatSegmentInfo], tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]],
        live_helper_reader: Callable[[AgentInfo, str], list[dict[str, Any]]] | None = None,
    ) -> None:
        """Register how its chat's usage totals read a finished agent's transcript, and a live agent's helper's events
        from before the live feed reached it (the app state's loaders and watchers)."""
        with self._lock:
            self._segment_events_loader = loader
            self._live_helper_reader = live_helper_reader

    def usage_segment_meta(self, segment: ChatSegmentInfo) -> SegmentMeta:
        """The accounts one agent of a chat ran on, and its session's last running cost (lock not held).

        From what this app knows of a live agent, else from the files beside its usage file.
        """
        agent = segment.agent
        usage_path = get_usage_state_path(agent.harness, agent.agent_state_dir)
        with self._lock:
            history = self._cost_history_by_agent.get(agent.id)
            usage_file = self._usage_file_by_agent.get(agent.id)
            counted = self._session_cost_by_agent.get(agent.id)
        if history is None:
            history = read_cost_history(usage_path.with_name(COST_BASELINE_NAME))
        if usage_file is None:
            usage_file = read_usage_state(usage_path)
        if counted is None:
            counted = read_session_cost_counter(usage_path.with_name(COST_BASELINE_NAME))
        # The session's cost as counted by its rises; one written before the counter was kept, as it last read.
        reported_cost = usage_file.session_cost_usd if usage_file is not None else None
        final_cost = counted.counted_usd if counted is not None and reported_cost is not None else reported_cost
        fallback_label = account_label_of(agent.harness, HARNESS_LABEL.get(agent.harness, agent.harness.value))
        harness = agent.harness

        return SegmentMeta(
            agent_id=agent.id,
            harness=agent.harness,
            started_at=segment.started_at,
            ended_at=segment.ended_at,
            is_active=segment.is_active,
            spans=spans_of(
                history,
                account_id_of(agent.harness, agent.labels),
                lambda account_id: self._account_name_or(account_id, harness, fallback_label),
                lambda account_id: self._account_billing(account_id, harness),
            ),
            final_session_cost_usd=final_cost,
            model_options=get_catalog(agent.harness).options,
        )

    def _account_name_or(self, account_id: str | None, harness: HarnessType, fallback: str) -> str:
        """The account's name as the usage panel shows it, else ``fallback`` (no account, or one the index lacks)."""
        name = self._account_view(account_id, harness).name if account_id is not None else None
        return name if name is not None else fallback

    def _account_billing(self, account_id: str | None, harness: HarnessType) -> BillingKind | None:
        """How the account is paid for; None with no account."""
        return self._account_view(account_id, harness).billing if account_id is not None else None

    def _account_view(self, account_id: str, harness: HarnessType) -> _AccountView:
        """An account's name (None when the index lacks it) and how it is paid for, read once per index change."""
        key = (account_id, harness)
        with self._lock:
            cached = self._account_view_by_key.get(key)
        if cached is not None:
            return cached
        try:
            name: str | None = account_label_for(account_id)
        except AccountError:
            name = None
        view = _AccountView(name=name, billing=billing_of_account(account_id, harness))
        with self._lock:
            self._account_view_by_key[key] = view
        return view

    def _on_accounts_index_changed(self, _key: str) -> None:
        """The accounts index changed: forget what was read from it and tell the pages.

        That is the account names and billing the usage panel shows, the finished agents' shares counted with them,
        and each tracked agent's billing, read again here (a re-sign-in can turn a plan into a pasted key). The live
        chats' running totals carry the same names and billing, so they are recounted on the usage poller's next pass.
        """
        with self._lock:
            self._account_view_by_key.clear()
            self._finished_segment_usage.clear()
            self._finished_usage_generation += 1
            account_by_agent = dict(self._billing_account_by_agent)
            harness_by_agent = {agent_id: agent.harness for agent_id, agent in self._agents.items()}
        billing_by_agent = {
            agent_id: billing_of_account(account_id, harness_by_agent[agent_id]) if account_id is not None else None
            for agent_id, account_id in account_by_agent.items()
            if agent_id in harness_by_agent
        }
        is_changed = False
        with self._lock:
            for agent_id, billing in billing_by_agent.items():
                # An agent that moved account meanwhile had its billing read for the new one already.
                if self._billing_account_by_agent.get(agent_id) == account_by_agent[agent_id]:
                    self._billing_by_agent[agent_id] = billing
                    is_changed = self._apply_usage_locked(agent_id) or is_changed
            self._usage_totals_stale_agents.update(self._usage_ledger_by_agent)
        if is_changed:
            self._schedule_usage_broadcast()
        self._broadcaster.broadcast_accounts_updated()

    def _seed_live_helpers(self, segment: ChatSegmentInfo) -> None:
        """Fold in, once each, the events a live agent's helpers wrote before the live feed reached them: the feed
        starts from the main conversation's backlog, so an earlier helper's lane arrives only by this read (lock not
        held)."""
        agent_id = segment.agent.id
        with self._lock:
            ledger = self._usage_ledger_by_agent.get(agent_id)
            reader = self._live_helper_reader
            seeded = self._seeded_helpers_by_agent.setdefault(agent_id, set())
            pending = (
                []
                if ledger is None or reader is None
                else [helper.session_id for helper in ledger.helpers() if helper.session_id not in seeded]
            )
        for session_id in pending:
            events = reader(segment.agent, session_id) if reader is not None else []
            with self._lock:
                seeded.add(session_id)
                ledger_now = self._usage_ledger_by_agent.get(agent_id)
                # Read under the lock, as ``update_session_events`` does, so a re-pricing never lands between the
                # read and the fold.
                if ledger_now is not None:
                    ledger_now.fold(events, prices=self.current_prices(), lane=session_id)

    def _counted_finished_usage(self, segment: ChatSegmentInfo, live_agent_id: str) -> SegmentUsage | None:
        """A finished agent's share as already counted; None when it is not yet, and then its read is queued for the
        finished-usage reader, which recounts ``live_agent_id``'s chat once it is in (lock not held)."""
        key = _finished_usage_key(segment)
        with self._lock:
            cached = self._finished_segment_usage.get(key)
            if cached is not None:
                return cached
            if self._segment_events_loader is None:
                return None
            self._finished_usage_reads.setdefault(
                key, _FinishedUsageRead(segment=segment, live_agent_id=live_agent_id)
            )
            is_reader_started = not self._is_finished_usage_reader_running
            self._is_finished_usage_reader_running = True
        if is_reader_started:
            threading.Thread(target=self._read_finished_usages, name="usage-finished-read", daemon=True).start()
        return None

    def _read_finished_usages(self) -> None:
        """Count the queued finished agents' shares one at a time, then end; each counted one (or one whose read
        failed, to try again) has its chat recounted on the usage poller's next pass."""
        read = self._next_finished_usage_read()
        while read is not None:
            # Counted, the share is cached (unless prices or accounts changed meanwhile: the next recount queues it
            # again); a read that fails is logged and tried again on that recount.
            call_guarded(
                lambda read=read: self._finished_usage(read.segment),
                f"usage-finished-read: counting the usage of finished agent {read.segment.agent.id} failed",
            )
            with self._lock:
                self._finished_usage_reads.pop(_finished_usage_key(read.segment), None)
                self._usage_totals_stale_agents.add(read.live_agent_id)
            read = self._next_finished_usage_read()

    def _next_finished_usage_read(self) -> _FinishedUsageRead | None:
        """The oldest queued finished-usage read; None, with the reader marked ended, when none is left."""
        with self._lock:
            read = next(iter(self._finished_usage_reads.values()), None)
            if read is None:
                self._is_finished_usage_reader_running = False
            return read

    def _finished_usage(self, segment: ChatSegmentInfo) -> SegmentUsage | None:
        """A finished agent's share of its chat's usage, counted from its transcript once (lock not held)."""
        key = _finished_usage_key(segment)
        with self._lock:
            cached = self._finished_segment_usage.get(key)
            loader = self._segment_events_loader
            generation = self._finished_usage_generation
        if cached is not None:
            return cached
        if loader is None:
            return None
        main_events, helper_events = loader(segment)
        usage = segment_usage(
            ledger_of(main_events, helper_events, self.current_prices()), self.usage_segment_meta(segment)
        )
        with self._lock:
            if generation != self._finished_usage_generation:
                # Counted at prices, or with accounts, that have since changed: used once, never cached.
                return usage
            if len(self._finished_segment_usage) >= _MAX_FINISHED_SEGMENT_USAGE:
                self._finished_segment_usage.pop(next(iter(self._finished_segment_usage)))
            self._finished_segment_usage[key] = usage
        return usage

    def current_prices(self) -> Mapping[str, Any]:
        """The list prices replies are estimated at now; {} with no table, or before its first fetch lands."""
        return self._model_prices.prices() if self._model_prices is not None else {}

    def reprice_usage(self) -> None:
        """A newer price table landed: estimate every unpriced reply again and push the chats' new costs.

        Replies are counted once as they arrive, so without this a table fetched after they were counted (the
        first fetch on a new workspace) would price nothing until the app restarted.
        """
        prices = self.current_prices()
        with self._lock:
            for ledger in self._usage_ledger_by_agent.values():
                ledger.reprice(prices)
            for agent_id in list(self._usage_ledger_by_agent):
                self._apply_usage_locked(agent_id)
            self._finished_segment_usage.clear()
            self._finished_usage_generation += 1
            agent_ids = list(self._usage_ledger_by_agent)
        for agent_id in agent_ids:
            self._refresh_usage_totals(agent_id)
        self._broadcast_chats_updated()

    def _refresh_usage_totals(self, agent_id: str) -> bool:
        """Re-derive the running usage totals of the chat ``agent_id`` is the live agent of; True on change.

        The live agent's figures come from its ledger, folded as its events arrived; each finished agent's from
        its transcript, read once. Lock not held: the segments and a finished transcript are read outside it.
        """
        segments = self.get_chat_segments(self.chat_id_of_agent(agent_id))
        if segments is None:
            return False
        active = next((segment for segment in segments if segment.is_active), None)
        if active is None or active.agent.id != agent_id:
            return False
        shares: list[SegmentUsage] = []
        for segment in segments:
            if segment.agent.harness is HarnessType.SEED or segment.is_active:
                continue
            finished = self._counted_finished_usage(segment, agent_id)
            if finished is None:
                # Recounted once the share is in: the reader marks this agent stale again.
                return False
            shares.append(finished)
        self._seed_live_helpers(active)
        meta = self.usage_segment_meta(active)
        with self._lock:
            agent_state = self._agents.get(agent_id)
            if agent_state is None:
                return False
            # A live agent none of whose events has arrived yet still carries its chat's earlier agents' totals.
            ledger = self._usage_ledger_by_agent.setdefault(agent_id, SegmentLedger())
            # The helpers' backlog just seeded into the ledger moves the card's figures too.
            is_card_changed = self._apply_usage_locked(agent_id)
            totals = totals_of(combine_segments([*shares, segment_usage(ledger, meta)]))
            if agent_state.usage_totals == totals:
                return is_card_changed
            current_state = self._agents[agent_id]
            self._agents[agent_id] = current_state.model_copy_update(
                to_update(current_state.field_ref().usage_totals, totals)
            )
        return True

    def _cost_history_on_account(
        self,
        agent_id: str,
        usage_path: Path,
        account_id: str | None,
        counted_before: SessionCostCounter | None,
        counted: SessionCostCounter | None,
    ) -> tuple[CostBaseline, ...]:
        """Every account the agent ran on, oldest first, each with where its costs started (lock not held).

        The last entry is the current account's. Seen moving to another account while running: a new entry, from
        the switch (the moment this app relabeled the agent, else now), with the session's counted cost as last read
        on the old account (``counted_before``). Seen first (at start): the saved history when its last entry is this
        account's; when it is another one's, the agent moved while the app was down, so a new entry from now, with the
        counted cost as it stands now (``counted``),
        rather than charging the old account's spend to this one; with none saved, one entry from the agent's start
        with nothing to subtract. Every change is saved beside the usage file, so a later restart counts from the same
        points and can tell a move made while the app was down.
        """
        history_path = usage_path.with_name(COST_BASELINE_NAME)
        with self._lock:
            is_switch = agent_id in self._billing_account_by_agent
            known = self._cost_history_by_agent.get(agent_id, ())
            # A noted switch dates the one move it was noted for, so it is used once.
            noted_switch = self._account_switch_by_agent.pop(agent_id, None)
        if is_switch:
            previous = known or read_cost_history(history_path)
            moved_at = _move_started_at(noted_switch, account_id, previous, time.time())
            entry = CostBaseline(
                account_id=account_id,
                session_cost_usd=counted_before.counted_usd if counted_before is not None else 0.0,
                started_at=moved_at,
            )
        else:
            previous = read_cost_history(history_path)
            if previous and previous[-1].account_id == account_id:
                return previous
            moved_at = _move_started_at(noted_switch, account_id, previous, time.time())
            if not previous:
                entry = CostBaseline(account_id=account_id, session_cost_usd=0.0)
            else:
                entry = CostBaseline(
                    account_id=account_id,
                    session_cost_usd=counted.counted_usd if counted is not None else 0.0,
                    started_at=moved_at,
                )
        # A label that flickers mid-switch must not leave a near-empty span behind.
        history = with_account_move(previous, entry) if is_switch else (*previous, entry)
        self._save_cost_history(agent_id, history_path, history, counted)
        return history

    def _save_cost_history(
        self,
        agent_id: str,
        history_path: Path,
        history: tuple[CostBaseline, ...],
        counted: SessionCostCounter | None,
    ) -> None:
        """Save an agent's account history and counted session cost beside its usage file (lock not held)."""
        # A harness that has not made its state directory yet has nothing to count from; nothing to save.
        if not history_path.parent.is_dir():
            return
        try:
            write_cost_history(history_path, history, counted)
        except OSError as error:
            _loguru_logger.warning("Could not save the cost history for {}: {}", agent_id, error)

    def _current_cost_baseline_locked(self, agent_id: str) -> CostBaseline | None:
        """Where the agent's current account's costs start: its history's last entry; None before it is known."""
        history = self._cost_history_by_agent.get(agent_id, ())
        return history[-1] if history else None

    def _apply_usage_locked(self, agent_id: str) -> bool:
        """Re-derive the agent's usage from its own file, its account's limits and its ledger; True on change."""
        agent_state = self._agents.get(agent_id)
        if agent_state is None:
            return False
        ledger = self._usage_ledger_by_agent.get(agent_id)
        usage_file = self._usage_file_by_agent.get(agent_id)
        baseline = self._current_cost_baseline_locked(agent_id)
        counted = self._session_cost_by_agent.get(agent_id)
        # The session's cost as counted by its rises, while its harness reports one.
        is_cost_reported = usage_file is not None and usage_file.session_cost_usd is not None
        session_cost = counted.counted_usd if counted is not None and is_cost_reported else None
        replies = (
            None
            if ledger is None
            else reply_figures_of(
                ledger,
                baseline.started_at if baseline is not None else None,
                cost_since(session_cost, baseline.session_cost_usd if baseline is not None else 0.0),
            )
        )
        # A harness that writes no usage file (pi) still has its transcript's tokens and costs to show.
        if usage_file is None and replies is not None and replies.input_tokens is not None:
            usage_file = UsageStateFile()
        usage = (
            None
            if usage_file is None
            else derive_usage(
                usage_file,
                self._account_limits_by_key.get(self._usage_account_key_locked(agent_id, agent_state)),
                replies,
                time.time(),
                self._billing_by_agent.get(agent_id),
                baseline,
                session_cost,
            )
        )
        if self._usage_by_agent.get(agent_id) == usage and agent_state.usage == usage:
            return False
        self._usage_by_agent[agent_id] = usage
        self._agents[agent_id] = agent_state.model_copy_update(to_update(agent_state.field_ref().usage, usage))
        return True

    def _list_background_task_dirs(self) -> dict[str, Path]:
        """Each chat's background-task marker directory, keyed by the agent the chat runs on, from current ground truth.

        A handoff's successor is watched for its chat's markers from the pass that finds it the
        chat's active agent, and its first sighting reads them.
        """
        reader = self._background_tasks
        if reader is None:
            return {}
        with self._lock:
            dirs_by_agent: dict[str, Path] = {}
            for agent_id in self._agents:
                chat_id = self._chat_id_of_agent_if_active_locked(agent_id)
                if chat_id is not None:
                    dirs_by_agent[agent_id] = reader.chat_dir(chat_id)
            return dirs_by_agent

    def _chat_id_of_agent_if_active_locked(self, agent_id: str) -> ChatId | None:
        """The chat ``agent_id`` is the active agent of (the stand-in while it converges), or None. Lock held."""
        chat = self._resolve_chat_locked(self._chat_id_of_agent_locked(agent_id))
        if chat is None or chat.active_agent_id != agent_id:
            return None
        return chat.chat_id

    def _on_background_tasks_dir_changed(self, agent_id: str) -> None:
        """The marker directory of the chat ``agent_id`` runs changed: re-read its tasks and broadcast on change."""
        with self._lock:
            chat_id = self._chat_id_of_agent_if_active_locked(agent_id)
        if chat_id is not None:
            self._recompute_background_tasks(chat_id)

    def _recheck_busy_chats(self) -> None:
        """After each background-task poller pass, recheck what no file stamp shows.

        Counts the pass against every held finished-task removal and applies the ones no turn
        claimed. Re-reads every busy chat's markers: a marker goes stale when its process dies,
        which changes no file (a runner the memory shedder killed leaves its marker behind), and
        this is what returns such a chat to idle within a poll interval. Re-derives every closing
        turn, which its harness ends by removing a marker that nothing else re-reads.
        """
        with self._lock:
            busy_chat_ids = list(self._background_tasks_by_chat)
            closing_agent_ids = [agent_id for agent_id, agent in self._agents.items() if agent.is_turn_closing]
            unclaimed = self._age_finished_tasks_awaiting_turn_locked()
        for agent_id, held in unclaimed:
            self._remove_finished_tasks(agent_id, held.harness, held.task_ids, broadcast_on_change=True)
        for chat_id in busy_chat_ids:
            self._recompute_background_tasks(chat_id)
        # A turn's harness closes it by removing a marker, which nothing else re-reads unless an event follows.
        for agent_id in closing_agent_ids:
            self._recompute_activity_state(agent_id, broadcast_on_change=True)

    def _age_finished_tasks_awaiting_turn_locked(self) -> list[tuple[str, _FinishedTasksAwaitingTurn]]:
        """Count one pass against every held removal, and take out the ones no turn claimed in time."""
        unclaimed: list[tuple[str, _FinishedTasksAwaitingTurn]] = []
        for agent_id, held in list(self._finished_tasks_awaiting_turn_by_agent.items()):
            if held.passes_left <= 1:
                del self._finished_tasks_awaiting_turn_by_agent[agent_id]
                unclaimed.append((agent_id, held))
            else:
                self._finished_tasks_awaiting_turn_by_agent[agent_id] = held.model_copy_update(
                    to_update(held.field_ref().passes_left, held.passes_left - 1)
                )
        return unclaimed

    def _recompute_background_tasks(self, chat_id: ChatId, *, broadcast_on_change: bool = True) -> None:
        """Re-read a chat's live background tasks, and push the chats and the mid-turn set when they changed."""
        reader = self._background_tasks
        if reader is None:
            return
        with self._background_tasks_read_lock:
            tasks = reader.live_tasks(chat_id)
            with self._lock:
                if self._background_tasks_by_chat.get(chat_id, ()) == tasks:
                    return
                if tasks:
                    self._background_tasks_by_chat[chat_id] = tasks
                else:
                    self._background_tasks_by_chat.pop(chat_id, None)
        if broadcast_on_change:
            self._broadcast_chats_updated()
        self._report_mid_turn_chats()

    def forget_finished_tasks(self, agent_id: str, harness: HarnessType, task_ids: tuple[str, ...]) -> None:
        """Drop the markers of an agent's harness-native tasks its transcript reports as over.

        A harness's turn-end hook only copies the tasks still listed when a turn ends normally, so
        a turn the user interrupts, or one that fails, would leave a finished task's marker live
        until the next turn end, or the harness's exit. The transcript records every task's end,
        whatever the turn then does.

        The notice lands a moment before the turn it starts reads as in flight, so with no turn in
        flight the removal waits for that turn's start and goes out with it: the chat goes from
        background to working, never through idle (which would flash the chat list's done check).
        """
        if self._background_tasks is None:
            return
        with self._lock:
            if not is_turn_in_flight(self._activity_state_by_agent.get(agent_id)):
                earlier = self._finished_tasks_awaiting_turn_by_agent.get(agent_id)
                earlier_ids = earlier.task_ids if earlier is not None else ()
                self._finished_tasks_awaiting_turn_by_agent[agent_id] = _FinishedTasksAwaitingTurn(
                    harness=harness,
                    task_ids=tuple(dict.fromkeys(earlier_ids + task_ids)),
                    passes_left=_FINISHED_TASK_TURN_GRACE_PASSES,
                )
                return
        self._remove_finished_tasks(agent_id, harness, task_ids, broadcast_on_change=True)

    def _remove_finished_tasks(
        self, agent_id: str, harness: HarnessType, task_ids: tuple[str, ...], *, broadcast_on_change: bool
    ) -> None:
        reader = self._background_tasks
        if reader is None:
            return
        with self._lock:
            chat_id = self._chat_id_of_agent_locked(agent_id)
        try:
            reader.remove_harness_tasks(chat_id, harness, task_ids)
        except OSError as e:
            _loguru_logger.warning(
                "Could not remove the finished background tasks {} of {}: {}", task_ids, agent_id, e
            )
            return
        self._recompute_background_tasks(chat_id, broadcast_on_change=broadcast_on_change)

    def claim_unreported_runner_ends(self, chat_id: ChatId) -> tuple[BackgroundTask, ...]:
        """Take out the chat's ``run_in_background.py`` tasks whose runner died before it reported, for the caller to
        tell the chat's agent of; none when this app reads no markers or the chat's cannot be read."""
        reader = self._background_tasks
        if reader is None:
            return ()
        try:
            return reader.claim_unreported_runner_ends(chat_id)
        except OSError as e:
            _loguru_logger.warning("Could not read the unreported background tasks of chat {}: {}", chat_id, e)
            return ()

    def _background_tasks_of_chat(self, chat_id: ChatId) -> tuple[BackgroundTask, ...]:
        with self._lock:
            return self._background_tasks_by_chat.get(chat_id, ())

    def busy_state_of_agent(self, agent_id: str, labels: Mapping[str, str]) -> AgentBusyState:
        """Whether an agent will resume on its own, the chat it belongs to, and that chat's pending tasks.

        The chat is the one a record names the agent in, else its ``chat_id`` label, else the
        agent itself. Only the agent a chat runs on carries the chat's tasks; any agent with a
        turn in flight is busy.
        """
        with self._lock:
            agent = self._agents.get(agent_id)
            record = self._record_naming_locked(agent_id)
            chat_id = record.chat_id if record is not None else ChatId(labels.get(CHAT_ID_LABEL_KEY) or agent_id)
            active_chat_id = self._chat_id_of_agent_if_active_locked(agent_id)
            tasks = () if active_chat_id is None else self._background_tasks_by_chat.get(active_chat_id, ())
        is_turn_running = agent is not None and (is_turn_in_flight(agent.activity_state) or agent.is_turn_closing)
        return AgentBusyState(chat_id=chat_id, is_busy=is_turn_running or bool(tasks), background_tasks=tasks)

    def last_engaged_at_of_chat(self, chat_id: ChatId) -> float | None:
        """Epoch seconds of the latest engagement with a chat, the clock its memory priority ages on."""
        return self._oom_prioritizer.last_engaged_at(chat_id)

    def _list_compacting_marker_paths(self) -> dict[str, Path]:
        return self._list_tracker_marker_paths(lambda tracker: tracker.compacting_marker_filename)

    def _list_polled_active_marker_paths(self) -> dict[str, Path]:
        return self._list_tracker_marker_paths(
            lambda tracker: tracker.active_marker_filename if tracker.is_active_marker_polled else None
        )

    def _list_tracker_marker_paths(
        self, filename_of: Callable[[HarnessActivityTracker], str | None]
    ) -> dict[str, Path]:
        """Each tracked agent's marker that ``filename_of`` names for its tracker, skipping the trackers it names none for."""
        with self._lock:
            filename_by_agent = {
                agent_id: filename_of(tracker) for agent_id, tracker in self._activity_tracker_by_agent.items()
            }
        return {
            agent_id: self._get_agent_state_dir(agent_id) / filename
            for agent_id, filename in filename_by_agent.items()
            if filename is not None
        }

    def _on_activity_marker_changed(self, agent_id: str) -> None:
        self._recompute_activity_state(agent_id, broadcast_on_change=True)

    # Agent-level: compaction status (``compaction_status.py``).

    def note_compaction_requested(self, agent_id: str, cause: CompactionCause, requested_at: float) -> None:
        """Show the agent as COMPACTING from a compaction this chat asked for, until it finishes.

        ``requested_at`` is a ``time.monotonic()`` reading. The request is also recorded in the
        agent's ``compaction_request.json``, so its cause outlives this process's memory of it.
        """
        with self._lock:
            self._compaction_pending_by_agent[agent_id] = (requested_at, cause)
        _loguru_logger.info("autocompact: compaction pending agent={} cause={}", agent_id, cause.value)
        self._record_compaction_request(agent_id, cause, _monotonic_to_epoch(requested_at, time.time()))
        self._recompute_activity_state(agent_id, broadcast_on_change=True)

    def _record_compaction_request(self, agent_id: str, cause: CompactionCause, requested_at: float) -> None:
        state_dir = self._get_agent_state_dir(agent_id)
        # An agent on another host has no local state dir, and nothing local would read the record.
        if not state_dir.is_dir():
            return
        try:
            write_compaction_request(state_dir / COMPACTION_REQUEST_FILENAME, cause, requested_at)
        except OSError as e:
            _loguru_logger.warning("Failed to record the compaction request of agent {}: {}", agent_id, e)

    def note_sweep_started(self, agent_names: Sequence[str]) -> None:
        """The idle sweep handed these agents to mngr: until it returns, a compaction of one is the sweep's."""
        started_at = time.monotonic()
        requested_names = set(agent_names)
        with self._lock:
            self._sweep_started_at_by_agent = {
                agent.id: started_at for agent in self._agents.values() if agent.name in requested_names
            }

    def note_sweep_finished(self) -> None:
        """The idle sweep's plugin call returned and its requests were reported."""
        with self._lock:
            self._sweep_started_at_by_agent = {}

    def note_sweep_compaction_requested(self, agent_name: str) -> None:
        """The idle sweep asked mngr to compact the agent with this name: show it as COMPACTING.

        The sweep reports a request only once every send has returned, so the request is dated
        from the sweep's start (or, outside a sweep, from mngr's slash-command confirmation window
        earlier), and a compaction that already finished meanwhile is not shown again.
        """
        with self._lock:
            agent_id = next((agent.id for agent in self._agents.values() if agent.name == agent_name), None)
            sweep_started_at = None if agent_id is None else self._sweep_started_at_by_agent.get(agent_id)
            finished_at = None if agent_id is None else self._compaction_finished_at_by_agent.get(agent_id)
        if agent_id is None:
            _loguru_logger.debug("Skipped the compaction status of agent {}, which is no longer tracked", agent_name)
            return
        requested_at = (
            time.monotonic() - RELAXED_CONFIRMATION_TIMEOUT_SECONDS if sweep_started_at is None else sweep_started_at
        )
        if finished_at is not None and finished_at >= requested_at:
            _loguru_logger.debug(
                "Skipped the compaction status of agent {}: its compaction already finished", agent_id
            )
            return
        self.note_compaction_requested(agent_id, CompactionCause.IDLE, requested_at)

    def _sweep_cause_of(self, agent_id: str) -> CompactionCause | None:
        """IDLE while the agent is a candidate of the idle sweep in flight, else None."""
        with self._lock:
            return CompactionCause.IDLE if agent_id in self._sweep_started_at_by_agent else None

    def is_compaction_in_flight(self, agent_info: AgentInfo) -> bool:
        """Whether the agent is compacting by a fresh ``compacting`` marker or a live request of this chat."""
        with self._lock:
            pending = self._compaction_pending_by_agent.get(agent_info.id)
        live = self._resolve_live_compaction(
            agent_info.id, agent_info.agent_state_dir, get_harness_spec(agent_info.harness).tracker_class, pending
        )
        return live.marker_cause is not None or live.pending_cause is not None

    def clear_compaction_after_interrupt(self, agent_info: AgentInfo) -> None:
        """Forget the agent's compaction after an interrupt actually ran (a cancel chord or a restart).

        A cancelled compaction fires no completion (no ``PostCompact``, no compacted event), so
        the harness's ``compacting`` marker and this chat's pending request are dropped here. The
        remembered cause stays: a compaction the interrupt came too late for still ends with its
        compacted event, which consumes it.
        """
        with self._lock:
            is_pending_cleared = self._compaction_pending_by_agent.pop(agent_info.id, None) is not None
        is_marker_cleared = False
        marker_filename = get_harness_spec(agent_info.harness).tracker_class.compacting_marker_filename
        if marker_filename is not None:
            try:
                (agent_info.agent_state_dir / marker_filename).unlink()
                is_marker_cleared = True
            except FileNotFoundError:
                pass
            except OSError as e:
                _loguru_logger.warning("Failed to remove the compacting marker of agent {}: {}", agent_info.id, e)
        if is_pending_cleared or is_marker_cleared:
            _loguru_logger.info("autocompact: compaction cleared by interrupt agent={}", agent_info.id)
        self._recompute_activity_state(agent_info.id, broadcast_on_change=True)

    def stamp_compaction_events(self, agent_info: AgentInfo, events: list[dict[str, Any]]) -> None:
        """Stamp the agent's newly parsed compacted events with ``compaction_cause`` and end the compaction.

        The events are the stored ones, so a reload sees the same cause. Only events of the
        current compaction count: a re-broadcast of an earlier compaction must not end this one.
        """
        compacted_events = [event for event in events if is_context_compacted_event(event)]
        if not compacted_events:
            return
        agent_id = agent_info.id
        now = time.time()
        with self._lock:
            pending = self._compaction_pending_by_agent.get(agent_id)
            cause_seen_at = self._compaction_cause_seen_at_by_agent.get(agent_id)
            remembered_cause = (
                self._compaction_cause_by_agent.get(agent_id)
                if cause_seen_at is not None and time.monotonic() - cause_seen_at < PENDING_COMPACTION_TIMEOUT_SECONDS
                else None
            )
        pending_requested_at = None if pending is None else _monotonic_to_epoch(pending[0], now)
        current_events = [
            event for event in compacted_events if _is_current_compaction_event(event, now, pending_requested_at)
        ]
        if not current_events:
            return
        cause = self._resolve_finished_compaction_cause(agent_info, remembered_cause, pending, current_events, now)
        for event in current_events:
            event[COMPACTION_CAUSE_FIELD] = None if cause is None else cause.value
        with self._lock:
            is_pending_cleared = self._compaction_pending_by_agent.pop(agent_id, None) is not None
            is_cause_cleared = self._compaction_cause_by_agent.pop(agent_id, None) is not None
            self._compaction_cause_seen_at_by_agent.pop(agent_id, None)
            self._compaction_finished_at_by_agent[agent_id] = time.monotonic()
        if is_pending_cleared or is_cause_cleared:
            _loguru_logger.info(
                "autocompact: compaction finished agent={} cause={}",
                agent_id,
                "unknown" if cause is None else cause.value,
            )
        if is_pending_cleared:
            self._recompute_activity_state(agent_id, broadcast_on_change=True)

    def _resolve_finished_compaction_cause(
        self,
        agent_info: AgentInfo,
        remembered_cause: CompactionCause | None,
        pending: tuple[float, CompactionCause] | None,
        events: list[dict[str, Any]],
        now: float,
    ) -> CompactionCause | None:
        """The cause a finished compaction's events carry, from the most to the least direct record of it."""
        if remembered_cause is not None:
            return remembered_cause
        if pending is not None:
            return pending[1]
        sweep_cause = self._sweep_cause_of(agent_info.id)
        if sweep_cause is not None:
            return sweep_cause
        state_dir = agent_info.agent_state_dir
        request = read_compaction_request(state_dir / COMPACTION_REQUEST_FILENAME, now)
        if request is not None:
            seconds_since_request = _latest_event_epoch(events, now) - request.requested_at
            if 0.0 <= seconds_since_request <= PENDING_COMPACTION_TIMEOUT_SECONDS:
                return request.cause
        record_filename = get_harness_spec(agent_info.harness).tracker_class.last_compaction_filename
        return _read_last_compaction_cause(state_dir, record_filename, now)

    def _resolve_live_compaction(
        self,
        agent_id: str,
        state_dir: Path,
        tracker_class: type[HarnessActivityTracker],
        pending: tuple[float, CompactionCause] | None,
    ) -> _LiveCompaction:
        """The compaction signals live for the agent right now: a fresh marker's cause and a live request's.

        The tracker class declares the harness's ``compacting`` marker and completion record (both
        None for a harness whose mngr plugin writes neither). Also drops a pending request that
        expired or that a later completion record shows finished; a fresh marker keeps the request,
        whose compaction is still running. Runs outside the lock: it reads files.
        """
        now = time.time()
        marker_filename = tracker_class.compacting_marker_filename
        marker = None if marker_filename is None else read_compaction_signal(state_dir / marker_filename, now)
        marker_age_seconds = None if marker is None else now - marker.written_at
        is_marker_fresh = marker_age_seconds is not None and marker_age_seconds < PENDING_COMPACTION_TIMEOUT_SECONDS
        live_pending = pending if is_marker_fresh else self._expire_pending_compaction(agent_id, pending)
        pending_cause = None if live_pending is None else live_pending[1]
        if marker_filename is None:
            return _LiveCompaction(marker_cause=None, pending_cause=pending_cause)
        if marker is not None and marker_age_seconds is not None:
            if is_marker_fresh:
                requested_cause = self._sweep_cause_of(agent_id) if pending_cause is None else pending_cause
                return _LiveCompaction(
                    marker_cause=cause_of_compacting_marker(marker.trigger, requested_cause),
                    pending_cause=pending_cause,
                )
            self._log_stale_compacting_marker_once(agent_id, marker, marker_age_seconds)
            return _LiveCompaction(marker_cause=None, pending_cause=pending_cause)
        record_filename = tracker_class.last_compaction_filename
        if live_pending is None or record_filename is None:
            return _LiveCompaction(marker_cause=None, pending_cause=pending_cause)
        record_modified_at = _read_mtime(state_dir / record_filename)
        if record_modified_at is not None and record_modified_at >= _monotonic_to_epoch(live_pending[0], now):
            with self._lock:
                if self._compaction_pending_by_agent.get(agent_id) == live_pending:
                    del self._compaction_pending_by_agent[agent_id]
            return _LiveCompaction(marker_cause=None, pending_cause=None)
        return _LiveCompaction(marker_cause=None, pending_cause=pending_cause)

    def _expire_pending_compaction(
        self, agent_id: str, pending: tuple[float, CompactionCause] | None
    ) -> tuple[float, CompactionCause] | None:
        """The pending request if it is younger than its timeout; an older one is dropped (with its cause)."""
        if pending is None:
            return None
        requested_at, cause = pending
        timeout_seconds = (
            PENDING_COMPACTION_TIMEOUT_SECONDS
            if self._has_session_watcher(agent_id)
            else UNWATCHED_PENDING_COMPACTION_TIMEOUT_SECONDS
        )
        if time.monotonic() - requested_at < timeout_seconds:
            return pending
        with self._lock:
            if self._compaction_pending_by_agent.get(agent_id) == pending:
                del self._compaction_pending_by_agent[agent_id]
                self._compaction_cause_by_agent.pop(agent_id, None)
                self._compaction_cause_seen_at_by_agent.pop(agent_id, None)
        _loguru_logger.info("autocompact: compaction pending expired agent={} cause={}", agent_id, cause.value)
        return None

    def _log_stale_compacting_marker_once(self, agent_id: str, marker: CompactionSignal, age_seconds: float) -> None:
        with self._lock:
            if self._logged_stale_compacting_marker_by_agent.get(agent_id) == marker.written_at:
                return
            self._logged_stale_compacting_marker_by_agent[agent_id] = marker.written_at
        _loguru_logger.info("autocompact: stale compacting marker ignored agent={} age={:.0f}", agent_id, age_seconds)

    def _recompute_model_choice(self, agent_id: str, *, broadcast_on_change: bool, force: bool = False) -> None:
        """Recompute an agent's model choice from its live state file, then cache/broadcast it.

        Mirrors ``_recompute_activity_state``: the disk read runs outside the lock,
        the no-op guard suppresses an unchanged broadcast, and ``model_copy`` updates
        only the ``model_choice`` slot. ``force`` bypasses the no-op guard so the
        switch endpoint can push one authoritative choice even when the switch left
        the derived value unchanged -- otherwise an optimistic pending pick that
        resolves to the same value would never be superseded on the frontend.
        """
        # Resolve the harness first (like the activity recompute resolves its tracker): it
        # names the state file to read, and the read must stay outside the lock.
        with self._lock:
            harness_state = self._agents.get(agent_id)
        if harness_state is None:
            return
        # The disk read (model_state.json) stays outside the lock. Only harness +
        # state dir are needed -- not claude_config_dir, which would cost an env-file read.
        identity = read_model_identity(
            get_model_state_path(harness_state.harness, self._get_agent_state_dir(agent_id))
        )
        # The match SOURCE is per-agent for a dynamic harness (codex): its options come from the
        # cached model/list, not a static catalog. Computed OUTSIDE the lock (it takes the lock
        # itself), then matched below -- the matcher, read, and broadcast are otherwise unchanged.
        options = self._model_options_for(harness_state)
        with self._lock:
            agent_state = self._agents.get(agent_id)
            if agent_state is None:
                return
            # identity is None when the harness has recorded no model yet (e.g. before a
            # session's first statusline fire, or a remote agent) -> no choice, no slots.
            if identity is None:
                choice: ModelChoice | None = None
            else:
                choice = resolve_model_choice(identity, options)
            old_choice = self._model_choice_by_agent.get(agent_id)
            if not force and old_choice == choice and agent_state.model_choice == choice:
                return
            self._model_choice_by_agent[agent_id] = choice
            self._agents[agent_id] = agent_state.model_copy_update(
                to_update(agent_state.field_ref().model_choice, choice)
            )
        if broadcast_on_change:
            self._broadcast_chats_updated()

    def refresh_model_choice(self, agent_id: str) -> None:
        """Force one authoritative model-choice broadcast (bypassing the no-op guard).

        Called after a switch so the optimistic frontend reconciles even when the
        switch left the derived value unchanged.
        """
        self._recompute_model_choice(agent_id, broadcast_on_change=True, force=True)

    def _read_process_started_at(self, agent_id: str, marker_filename: str) -> float | None:
        """Return the mtime of the agent's ``*_process_started`` marker, or None.

        mngr touches this marker on every startup/resume (a fresh, not-mid-turn
        agent process), so its mtime is the boundary the activity tracker
        compares transcript timestamps against. The filename is harness-specific
        (``HarnessActivityTracker.marker_filename``) because each mngr plugin
        writes its own -- ``claude_process_started`` / ``codex_process_started``.
        Returns ``None`` when the marker is absent (e.g. an agent that has not
        restarted since the marker was introduced) so the staleness override
        simply does not fire.
        """
        marker = self._get_agent_state_dir(agent_id) / marker_filename
        try:
            return marker.stat().st_mtime
        except OSError:
            return None

    def _read_agent_process_started_at(self, agent_id: str) -> float | None:
        """Return the agent's process-start mtime, resolving its marker by harness.

        The OOM prioritizer reaches this with a chat's active agent id (through
        ``_read_active_process_started_at``), but the marker filename is
        harness-specific (see ``_read_process_started_at``), so it comes from the
        agent's ``HarnessSpec`` -- harness identity, known as soon as the agent is
        known. This deliberately does NOT ask the agent's activity tracker: a
        tracker is an instance registered by ``_ensure_activity_tracking``, which
        skips any agent with no local state dir and has not necessarily run for a
        just-discovered agent, so the prioritizer silently lost its aging for
        exactly the agents it most needs to age. Returns ``None`` only when the
        agent itself is unknown.
        """
        # Lock-free ``dict.get`` (atomic under the GIL), matching what this method did
        # before: the OOM prioritizer's callback calls it and so it can be invoked
        # from a thread that already holds ``_lock``, which is not reentrant.
        agent_state = self._agents.get(agent_id)
        if agent_state is None:
            return None
        marker_filename = get_harness_spec(agent_state.harness).process_started_marker_filename
        return self._read_process_started_at(agent_id, marker_filename)

    def _recompute_activity_state(self, agent_id: str, *, broadcast_on_change: bool) -> None:
        """Recompute activity state for ``agent_id`` from cached transcript signals.

        If the derived state differs from the previously cached state, the
        ``_agents`` entry is updated and (when ``broadcast_on_change`` is True)
        a ``chats_updated`` event is broadcast.

        Quietly does nothing when the agent is not being tracked for activity
        (e.g. a remote agent) or is no longer in ``_agents``.
        """
        # Resolve the tracker first: it names the markers to read, and the reads
        # must stay outside the lock (they are filesystem calls, not shared state).
        with self._lock:
            tracker = self._activity_tracker_by_agent.get(agent_id)
            recompute_agent_state = self._agents.get(agent_id)
            pending_compaction = self._compaction_pending_by_agent.get(agent_id)
        # A positively-dead lifecycle is the one signal a live backend cannot self-observe (an
        # abrupt daemon kill emits no idle sweep), so tell the session -- level-triggered on
        # every recompute and idempotent (codex reaps its connection + ephemeral queue chips;
        # a file session has nothing to drop). The tracker path below then settles the dot to
        # IDLE via the dead override.
        if recompute_agent_state is not None and is_lifecycle_dead(recompute_agent_state.state):
            with self._lock:
                dead_session = self._session_by_agent.get(agent_id)
            if dead_session is not None:
                dead_session.on_lifecycle_dead()
        if tracker is None:
            return
        # Re-read on every recompute so a restart that touches the marker is
        # reflected even when no new transcript events arrive -- the post-restart
        # observe snapshot drives the recompute.
        process_started_at = self._read_process_started_at(agent_id, tracker.marker_filename)
        # The turn-in-flight marker flips promptly at turn start/end, whereas the observe-reported
        # lifecycle state can miss a short turn -- so read it for a timely signal.
        is_active_marker_present = self._is_active_marker_present(agent_id, tracker)
        live_compaction = self._resolve_live_compaction(
            agent_id, self._get_agent_state_dir(agent_id), type(tracker), pending_compaction
        )
        with self._lock:
            if agent_id not in self._activity_tracked_agents:
                return
            agent_state = self._agents.get(agent_id)
            if agent_state is None:
                return
            # The universal gates (dead lifecycle -> IDLE, stale tail -> IDLE) are the base
            # tracker's own first steps -- structural, not a caller-side override -- and a dead
            # agent's IDLE still fires the level-triggered stale-queue sweep below.
            new_state = tracker.derive(
                lifecycle_state=agent_state.state,
                is_active_marker_present=is_active_marker_present,
                process_started_at=process_started_at,
            )
            # A request ended while the files were read (a compacted event stamped meanwhile) is over.
            pending_cause = (
                live_compaction.pending_cause
                if self._compaction_pending_by_agent.get(agent_id) == pending_compaction
                else None
            )
            # Never over a dead lifecycle: a dead process compacts nothing.
            compaction_cause = shown_compaction_cause(
                live_compaction.marker_cause,
                pending_cause,
                new_state,
                is_compaction_run_as_turn=tracker.is_compaction_run_as_turn,
            )
            is_cause_changed = False
            if compaction_cause is not None and not is_lifecycle_dead(agent_state.state):
                new_state = ActivityState.COMPACTING
                is_cause_changed = self._compaction_cause_by_agent.get(agent_id) is not compaction_cause
                self._compaction_cause_by_agent[agent_id] = compaction_cause
                self._compaction_cause_seen_at_by_agent[agent_id] = time.monotonic()
            was_interrupted = agent_id in self._interrupted_agent_ids
            if is_working_activity_state(new_state):
                self._interrupted_agent_ids.discard(agent_id)
            elif (
                is_turn_cut_off(
                    agent_state.state, is_active_marker_present, tracker.is_tail_mid_turn(process_started_at)
                )
                and not self._letting_go_counts_by_agent.get(agent_id, 0)
                and not self._is_archived_member_locked(agent_id)
                and not self._is_chat_switching_locked(agent_id)
            ):
                self._interrupted_agent_ids.add(agent_id)
            else:
                pass
            is_interrupted_changed = was_interrupted != (agent_id in self._interrupted_agent_ids)
            old_state = self._activity_state_by_agent.get(agent_id)
            was_turn_closing = agent_state.is_turn_closing
            # The transcript can end a turn before the harness closes it: Claude writes its final message, then runs
            # its Stop hooks, one of which records the background tasks the chat is left waiting on, and only then
            # clears the ``active`` marker. Until then the turn reads closing, so the chat never reads idle (done)
            # before its wait is known.
            is_turn_closing = (
                is_active_marker_present
                and new_state == ActivityState.IDLE
                and not is_lifecycle_dead(agent_state.state)
            )
            # The queued-message backstop is LEVEL-triggered, not edge-triggered: an
            # IDLE agent's harness queue is about to drain, so a queued survivor while
            # idle is either on its way in (Claude dequeues only after its end-of-turn
            # hooks; its backstop shows such entries as being sent for a grace period)
            # or stale -- an interrupt, our flush-restart SIGKILL, a crash, a hole in
            # the harness's own ledger (an enqueue with no matching leave), or a stale
            # entry re-surfaced by a backend restart's full replay (which sees no new
            # working->IDLE transition to sweep it). So run the backstop whenever the
            # agent is idle with a non-empty queue, even if the activity state itself
            # did not change this cycle -- an edge-only backstop leaves such survivors
            # stranded on an idle agent forever.
            is_idle = new_state == ActivityState.IDLE
            has_idle_queue = is_idle and bool(self._queued_messages_by_agent.get(agent_id))
            running_tool_call = tracker.running_tool_call if new_state == ActivityState.TOOL_RUNNING else None
            if (
                old_state == new_state
                and agent_state.activity_state == new_state.value
                and agent_state.running_tool_call == running_tool_call
                and not has_idle_queue
                and not is_cause_changed
                and was_turn_closing == is_turn_closing
                and not is_interrupted_changed
            ):
                return
            self._activity_state_by_agent[agent_id] = new_state
            # Update just these slots so any cached ``model_choice`` stays intact --
            # each derived field updates its own field without knowing the others'.
            self._agents[agent_id] = agent_state.model_copy_update(
                to_update(agent_state.field_ref().activity_state, new_state),
                to_update(agent_state.field_ref().running_tool_call, running_tool_call),
                to_update(agent_state.field_ref().is_turn_closing, is_turn_closing),
            )
            # An idle reading can predate the fold of the turn a leave just opened (the watcher
            # pushes the queue snapshot ahead of that turn's events), so the backstop may have
            # marked what is parked behind it; the working reading that follows undoes that.
            is_leaving_idle = (
                old_state == ActivityState.IDLE and not is_idle and bool(self._queued_messages_by_agent.get(agent_id))
            )
            if has_idle_queue:
                queue_handler = self._queue_idle_handler_by_agent.get(agent_id)
            elif is_leaving_idle:
                queue_handler = self._queue_busy_handler_by_agent.get(agent_id)
            else:
                queue_handler = None

        # The queue handler applies the watcher's queue backstop (or undoes it) and
        # returns the resulting snapshot; it calls into the watcher, so it runs outside
        # the lock, and its snapshot is folded into the same broadcast as the activity
        # state below. Runs regardless of ``broadcast_on_change`` (it is a state
        # mutation); only the broadcast itself is gated.
        handled_snapshot = queue_handler() if queue_handler is not None else None
        # A turn that just ended may have ended to wait on a background task, whose markers are
        # down before the turn reads as ended (mngr's Stop hook clears the ``active`` marker only
        # after the sibling hooks that write them). Reading them now, not on the poller's next
        # pass, publishes the end with its wait, so the chat never reads idle (done) in between.
        was_turn_open = is_turn_in_flight(old_state) or was_turn_closing
        ended_chat_id: ChatId | None = None
        if was_turn_open and not (is_turn_in_flight(new_state) or is_turn_closing):
            with self._lock:
                ended_chat_id = self._chat_id_of_agent_if_active_locked(agent_id)
            if ended_chat_id is not None:
                self._reply_stamps.record(ended_chat_id)
                self._recompute_background_tasks(ended_chat_id, broadcast_on_change=False)
        # The turn a finished task's notice started: its markers go now, in the broadcast that
        # shows the turn.
        if not is_turn_in_flight(old_state) and is_turn_in_flight(new_state):
            with self._lock:
                claimed = self._finished_tasks_awaiting_turn_by_agent.pop(agent_id, None)
            if claimed is not None:
                self._remove_finished_tasks(agent_id, claimed.harness, claimed.task_ids, broadcast_on_change=False)
        if handled_snapshot is not None:
            handled_queue = tuple(_queued_message_state(entry) for entry in handled_snapshot)
            with self._lock:
                handled_agent_state = self._agents.get(agent_id)
                if handled_agent_state is not None and handled_agent_state.queued_messages != handled_queue:
                    self._queued_messages_by_agent[agent_id] = handled_queue
                    self._agents[agent_id] = handled_agent_state.model_copy_update(
                        to_update(handled_agent_state.field_ref().queued_messages, handled_queue)
                    )

        if broadcast_on_change:
            self._broadcast_chats_updated()
        if ended_chat_id is not None and self._turn_end_listener is not None:
            self._turn_end_listener(ended_chat_id)

    def update_session_events(self, agent_id: str, events: list[dict[str, Any]]) -> None:
        """Fold a batch of transcript events into the agent's activity signals.

        Called with exactly the events the :class:`AgentSessionWatcher` just
        parsed -- the ``on_events`` fan-out in ``ChatAppState`` -- plus once at
        watcher build with the whole primed backlog (the seed). The tracker is
        incremental, so it never needs the full transcript again. Cheap to
        call: the tracker short circuits when none of its derived signals
        changed, so a streamed line that moves nothing skips both the recompute
        and its per-event marker stat.

        A permission request filed in the batch also sets the ``permission_request_filed``
        onboarding marker, whichever agent the batch is from. The activity signals are left
        alone for agents not being tracked for activity (e.g. remote agents, or stale
        callbacks for an agent that was just destroyed).
        """
        self._note_filed_permission_requests(events)
        is_pending_compaction_ended = self._end_pending_compaction_by_a_later_turn(agent_id, events)
        with self._lock:
            is_main_session_event = self._main_session_filter_by_agent.get(agent_id)
        # The filter asks the watcher, so it runs outside the lock.
        own_events = events if is_main_session_event is None else [e for e in events if is_main_session_event(e)]
        own_ids = {id(event) for event in own_events}
        with self._lock:
            # Every reply of the agent, split into the main conversation and its helpers, for the chat's running
            # totals and its usage card. Only a moved reply or helper changes them: a batch that only moves the
            # conversation's clock (a user message, a tool result) leaves both alone. The card is re-derived here,
            # from the ledger alone; the chat's totals, which read every agent of the chat, are recounted on the
            # usage poller's next pass, once however many batches landed since. The prices are read under the lock,
            # so a newer table's re-pricing (``reprice_usage``) comes either before this fold, at those prices, or
            # after it, and re-prices what it folded.
            prices = self.current_prices()
            is_ledger_new = agent_id in self._agents and agent_id not in self._usage_ledger_by_agent
            ledger = (
                self._usage_ledger_by_agent.setdefault(agent_id, SegmentLedger()) if agent_id in self._agents else None
            )
            counted_before = ledger.counted_revision if ledger is not None else 0
            if ledger is not None:
                ledger.fold(events, prices=prices, is_main=lambda event: id(event) in own_ids)
            is_counted_changed = ledger is not None and ledger.counted_revision != counted_before
            # A new ledger is a new live agent, whose chat's totals (the earlier agents' included) it carries from now.
            if is_counted_changed or is_ledger_new:
                self._usage_totals_stale_agents.add(agent_id)
            is_card_changed = is_counted_changed and self._apply_usage_locked(agent_id)
        if is_card_changed:
            self._schedule_usage_broadcast()
        with self._lock:
            if agent_id not in self._activity_tracked_agents:
                return
            agent_state = self._agents.get(agent_id)
            if agent_state is not None:
                _assert_special_kinds_declared(agent_state.harness, events)
            is_permission_state_changed = self._fold_pending_permissions_locked(agent_id, events)
            tracker = self._activity_tracker_by_agent.get(agent_id)
            is_activity_changed = tracker is not None and tracker.observe(own_events)
        # A filed request or its verdict flips the chat's ``attention`` status whether or not the
        # activity state moved, and the rail's status dot is drawn from these snapshots alone; the
        # recompute's own broadcast is skipped then so the batch announces itself once.
        if is_activity_changed or is_pending_compaction_ended:
            self._recompute_activity_state(agent_id, broadcast_on_change=not is_permission_state_changed)
        if is_permission_state_changed:
            self._broadcast_chats_updated()

    def _end_pending_compaction_by_a_later_turn(self, agent_id: str, events: list[dict[str, Any]]) -> bool:
        """End the agent's pending compaction request when one of ``events`` is a user turn begun after it.

        Only on a harness that keeps no ``compacting`` marker and compacts outside any turn (pi):
        it runs no turn while it compacts, so its compaction is over, or it refused it (pi reports
        a refusal nowhere the chat can read). Returns whether a request was ended.
        """
        with self._lock:
            tracker = self._activity_tracker_by_agent.get(agent_id)
            pending = self._compaction_pending_by_agent.get(agent_id)
        if tracker is None or pending is None:
            return False
        if tracker.compacting_marker_filename is not None or tracker.is_compaction_run_as_turn:
            return False
        requested_at, cause = pending
        if not _has_user_turn_since(events, _monotonic_to_epoch(requested_at, time.time())):
            return False
        with self._lock:
            if self._compaction_pending_by_agent.get(agent_id) != pending:
                return False
            del self._compaction_pending_by_agent[agent_id]
            self._compaction_cause_by_agent.pop(agent_id, None)
            self._compaction_cause_seen_at_by_agent.pop(agent_id, None)
        _loguru_logger.info("autocompact: compaction pending ended by a turn agent={} cause={}", agent_id, cause.value)
        return True

    def _note_filed_permission_requests(self, events: list[dict[str, Any]]) -> None:
        """Set the ``permission_request_filed`` onboarding marker when one of ``events`` files a permission
        request, in whichever chat, settled since or not. Once the marker is written this process leaves it be."""
        if self._is_permission_request_marker_set:
            return
        if not any(_filed_permission_request_id(event) is not None for event in events):
            return
        self._is_permission_request_marker_set = set_onboarding_marker(Marker.PERMISSION_REQUEST_FILED)

    def _fold_pending_permissions_locked(self, agent_id: str, events: list[dict[str, Any]]) -> bool:
        """Fold a batch of events into the agent's pending permission requests; True when the set changed.

        A tool result carrying the gateway's echoed ``permission_request`` object files a
        request (the same field the card renders from); a user message classified as a
        ``permission_resolution`` for that request id settles it. Must be called with the
        lock held.
        """
        pending = self._pending_permission_ids_by_agent.setdefault(agent_id, set())
        before = set(pending)
        for event in events:
            filed_request_id = _filed_permission_request_id(event)
            if filed_request_id is not None:
                pending.add(filed_request_id)
            if event.get("display") == DisplayKind.PERMISSION_RESOLUTION.value:
                resolved_id = event.get("request_id")
                if isinstance(resolved_id, str):
                    pending.discard(resolved_id)
        return pending != before

    def reset_activity_state(self, agent_id: str) -> None:
        """Force ``agent_id`` back to IDLE after an interrupt/restart.

        Interrupting an agent restarts its harness process. The restart abandons
        the session transcript mid-turn -- the last recorded event is still an
        unmatched ``tool_use`` or a ``tool_result`` -- so the transcript-derived
        activity state stays pinned at TOOL_RUNNING / THINKING until the user
        sends another message. The restart is a backend action that the
        transcript never records, so the backend must reset the derived signals
        explicitly; ``HarnessActivityTracker.reset`` clears whichever signals
        that harness caches, making its derive settle on IDLE.

        No-op for agents not being tracked for activity (remote agents, or a
        callback racing with destruction).
        """
        with self._lock:
            if agent_id not in self._activity_tracked_agents:
                return
            tracker = self._activity_tracker_by_agent.get(agent_id)
            if tracker is None:
                return
            tracker.reset()
            # The restart was asked for, so the turn it cut short is not one the process lost.
            self._interrupted_agent_ids.discard(agent_id)
        self._recompute_activity_state(agent_id, broadcast_on_change=True)
