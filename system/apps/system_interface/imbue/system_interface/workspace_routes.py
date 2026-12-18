"""The workspace routes (``/api/workspace/...``): the state a workspace owns, read and changed over HTTP by a
client outside it, where a client used to run a command in the workspace.

This module holds only what turns a request into a call and an answer into a response. What each route does lives
in a library: the grants in ``share_grants``, the profile snapshot and the timezone in ``workspace_profile``, the
backup configuration in ``workspace_backup_setup``, the backup runs, the list of backups and the export of one in
``workspace_backups``, and the updates in ``workspace_update_control``. What the shell
itself holds comes from the shell: the workspace's apps and its first desktop's wallpaper, and the suggestion
switches and a message for a chat, which it passes to the app that keeps them, and a call to the workspace's
inbox, which it carries to the inbox app as it came.

A route asks for no more than the request guard already does: it reads the requester's identity, so a header that
does not parse is refused, and it does not ask for the owner, since whoever a proxy admits to this internal app
already reaches the terminal, and with it every file a route writes or a backup holds. Two routes are the
exception and answer the owner alone: the read of the backup credentials, which answers a secret to a client
outside the workspace, and the message for a chat, which is for what the owner's client tells an agent on the
owner's behalf. The inbox's route leaves who may call it to the inbox app, which reads the identity passed on.

A refusal is ``{"detail", "code"}`` under a 4xx, a route that could not do what it was asked is the same under a
5xx, and an answer that describes what the workspace did, including that it declined, is a 200 with an ``outcome``.
"""

import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final
from typing import TypeVar
from urllib.parse import urlencode

from app_manifest.registry import RegistryRow
from flask import Flask
from flask import Response
from flask import jsonify
from flask import request
from flask import send_file
from flask.typing import ResponseReturnValue
from loguru import logger
from pydantic import BaseModel
from pydantic import ValidationError
from share_grants.document import GrantEntries
from share_grants.document import GrantedIdentityEntry
from share_grants.document import GrantsMovedError
from share_grants.document import grant_entries
from share_grants.document import grant_lists_by_app
from share_grants.document import grant_shape_refusals
from share_grants.document import grants_entries
from share_grants.document import normalized_grants
from share_grants.document import read_sharing_state
from share_grants.document import replace_grants
from share_grants.grants import GrantList
from share_grants.grants import Grants
from workspace_backup_setup.destination import BackupDestinationRequest
from workspace_backup_setup.destination import describe_request_problems
from workspace_backup_setup.destination import request_backup_destination
from workspace_backup_setup.errors import BackupOperationRunningError
from workspace_backup_setup.errors import InvalidBackupDestinationError
from workspace_backup_setup.state import BackupCredentials
from workspace_backup_setup.state import BackupLeaseHolder
from workspace_backup_setup.state import BackupState
from workspace_backup_setup.state import read_backup_credentials
from workspace_backup_setup.state import read_backup_state
from workspace_backup_setup.state import workspace_id_from_environment
from workspace_backups.credentials import read_restic_credentials
from workspace_backups.errors import BackupsNotConfiguredError
from workspace_backups.errors import ExportRunningError
from workspace_backups.errors import InvalidBackupSettingsError
from workspace_backups.errors import NoRoomToExportError
from workspace_backups.errors import SnapshotsUnavailableError
from workspace_backups.errors import UnknownExportError
from workspace_backups.errors import UnknownSnapshotError
from workspace_backups.runs import ask_for_backup_run
from workspace_backups.runs import backup_events_directory
from workspace_backups.settings import read_verification_disabled
from workspace_backups.settings import write_backup_interval
from workspace_backups.settings import write_verification_disabled
from workspace_bare_scripts.backup_lease import HOLDER_SETUP
from workspace_bare_scripts.backup_lease import read_lease
from workspace_initial_data.status import read_initial_data_status
from workspace_profile.errors import InvalidProfileSnapshotError
from workspace_profile.errors import InvalidTimezoneError
from workspace_profile.errors import ProfileWriteError
from workspace_profile.snapshot import write_workspace_profile_snapshot
from workspace_profile.timezone import read_user_timezone
from workspace_profile.timezone import write_user_timezone
from workspace_update_control.agents import read_observed_agents
from workspace_update_control.control import AgentsReader
from workspace_update_control.control import arm_schedule
from workspace_update_control.control import cancel_schedule
from workspace_update_control.control import dismiss_start_failure
from workspace_update_control.control import install_cron_entry
from workspace_update_control.control import record_dismissals
from workspace_update_control.control import refresh_schedule
from workspace_update_control.control import skip_target
from workspace_update_control.control import start_update
from workspace_update_control.dispatcher import AgentEnvironment
from workspace_update_control.dispatcher import PROC_ROOT
from workspace_update_control.dispatcher import busy_agents
from workspace_update_control.protocol import OUTCOME_STARTING
from workspace_update_control.settings import InvalidUpdateSettingsError
from workspace_update_control.settings import take_update_settings
from workspace_update_control.state import read_update_state

from imbue.app_sdk.api_schema import AlternateResponse
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import SchemalessRoute
from imbue.app_sdk.errors import InvalidRequestBodyError
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.imbue_common.event_envelope import parse_iso_timestamp
from imbue.imbue_common.pure import pure
from imbue.system_interface.app_context import get_state
from imbue.system_interface.shell.chat_messages import NOT_AN_ANSWER_DETAIL
from imbue.system_interface.shell.chat_messages import pass_message_to_chat
from imbue.system_interface.shell.cloud_connections import change_cloud_connections
from imbue.system_interface.shell.cloud_connections import read_cloud_connections
from imbue.system_interface.shell.desktop_routes import wallpaper_directories
from imbue.system_interface.shell.errors import ChatAppUnavailableError
from imbue.system_interface.shell.errors import CloudConnectionsUnavailableError
from imbue.system_interface.shell.errors import CloudConnectionsUnsupportedError
from imbue.system_interface.shell.errors import SuggestionSettingsUnavailableError
from imbue.system_interface.shell.errors import SuggestionSettingsUnsupportedError
from imbue.system_interface.shell.notifications import InboxNotRegisteredError
from imbue.system_interface.shell.notifications import InboxServesNoSuchCallError
from imbue.system_interface.shell.notifications import InboxUnavailableError
from imbue.system_interface.shell.notifications import pass_to_inbox
from imbue.system_interface.shell.route_helpers import HTTP_ACCEPTED
from imbue.system_interface.shell.route_helpers import HTTP_BAD_REQUEST
from imbue.system_interface.shell.route_helpers import HTTP_CONFLICT
from imbue.system_interface.shell.route_helpers import HTTP_CREATED
from imbue.system_interface.shell.route_helpers import HTTP_FORBIDDEN
from imbue.system_interface.shell.route_helpers import HTTP_INTERNAL_ERROR
from imbue.system_interface.shell.route_helpers import HTTP_NOT_FOUND
from imbue.system_interface.shell.route_helpers import HTTP_NOT_IMPLEMENTED
from imbue.system_interface.shell.route_helpers import HTTP_NO_CONTENT
from imbue.system_interface.shell.route_helpers import HTTP_OK
from imbue.system_interface.shell.route_helpers import HTTP_SERVICE_UNAVAILABLE
from imbue.system_interface.shell.route_helpers import request_identity
from imbue.system_interface.shell.suggestion_settings import change_suggestion_switches
from imbue.system_interface.shell.suggestion_settings import read_suggestion_switches
from imbue.system_interface.shell.wallpapers import resolve_wallpaper_file
from imbue.system_interface.template_ref import read_template_ref
from imbue.system_interface.workspace_api_models import BackupExportRequest
from imbue.system_interface.workspace_api_models import BackupExportReserved
from imbue.system_interface.workspace_api_models import BackupOperationRunningRefusal
from imbue.system_interface.workspace_api_models import BackupSettingsRequest
from imbue.system_interface.workspace_api_models import BackupSnapshotsResponse
from imbue.system_interface.workspace_api_models import BackupVerificationModel
from imbue.system_interface.workspace_api_models import CODE_BACKUPS_NOT_CONFIGURED
from imbue.system_interface.workspace_api_models import CODE_BACKUP_OPERATION_RUNNING
from imbue.system_interface.workspace_api_models import CODE_CHAT_UNAVAILABLE
from imbue.system_interface.workspace_api_models import CODE_CLOUD_CONNECTIONS_UNAVAILABLE
from imbue.system_interface.workspace_api_models import CODE_CLOUD_CONNECTIONS_UNSUPPORTED
from imbue.system_interface.workspace_api_models import CODE_EXPORT_RUNNING
from imbue.system_interface.workspace_api_models import CODE_GRANTS_MOVED
from imbue.system_interface.workspace_api_models import CODE_GRANTS_UNREADABLE
from imbue.system_interface.workspace_api_models import CODE_INBOX_UNAVAILABLE
from imbue.system_interface.workspace_api_models import CODE_INVALID_DESTINATION
from imbue.system_interface.workspace_api_models import CODE_INVALID_GRANTS
from imbue.system_interface.workspace_api_models import CODE_INVALID_PROFILE
from imbue.system_interface.workspace_api_models import CODE_INVALID_REQUEST
from imbue.system_interface.workspace_api_models import CODE_INVALID_SETTINGS
from imbue.system_interface.workspace_api_models import CODE_INVALID_TIMEZONE
from imbue.system_interface.workspace_api_models import CODE_INVALID_UPDATE_SETTINGS
from imbue.system_interface.workspace_api_models import CODE_NOT_AT_WORKSPACE_ROOT
from imbue.system_interface.workspace_api_models import CODE_NO_INBOX
from imbue.system_interface.workspace_api_models import CODE_NO_ROOM_TO_EXPORT
from imbue.system_interface.workspace_api_models import CODE_OWNER_ONLY
from imbue.system_interface.workspace_api_models import CODE_PREVIEW
from imbue.system_interface.workspace_api_models import CODE_SNAPSHOTS_UNAVAILABLE
from imbue.system_interface.workspace_api_models import CODE_SUGGESTIONS_UNAVAILABLE
from imbue.system_interface.workspace_api_models import CODE_SUGGESTIONS_UNSUPPORTED
from imbue.system_interface.workspace_api_models import CODE_UNKNOWN_EXPORT
from imbue.system_interface.workspace_api_models import CODE_UNKNOWN_SNAPSHOT
from imbue.system_interface.workspace_api_models import CODE_WRITE_FAILED
from imbue.system_interface.workspace_api_models import ChatMessageAnswer
from imbue.system_interface.workspace_api_models import ChatMessageRefusal
from imbue.system_interface.workspace_api_models import ChatMessageRequest
from imbue.system_interface.workspace_api_models import CloudConnectionsRequest
from imbue.system_interface.workspace_api_models import CloudConnectionsResponse
from imbue.system_interface.workspace_api_models import GRANTS_ERROR_UNREADABLE
from imbue.system_interface.workspace_api_models import GRANTS_PER_APP_KEY
from imbue.system_interface.workspace_api_models import GrantListModel
from imbue.system_interface.workspace_api_models import GrantRefusalEntry
from imbue.system_interface.workspace_api_models import GrantsDocumentModel
from imbue.system_interface.workspace_api_models import GrantsStoredResponse
from imbue.system_interface.workspace_api_models import InvalidGrantsError
from imbue.system_interface.workspace_api_models import MovedGrantsError
from imbue.system_interface.workspace_api_models import OPERATION_APPS_READ
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_CREDENTIALS_READ
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_DESTINATION_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_EXPORT_READ
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_EXPORT_START
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_READ
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_RUN_START
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_SETTINGS_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_SNAPSHOTS_READ
from imbue.system_interface.workspace_api_models import OPERATION_BACKUPS_VERIFICATION_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_CHATS_MESSAGE_SEND
from imbue.system_interface.workspace_api_models import OPERATION_CLOUD_CONNECTIONS_READ
from imbue.system_interface.workspace_api_models import OPERATION_CLOUD_CONNECTIONS_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_NOTIFICATIONS_READ
from imbue.system_interface.workspace_api_models import OPERATION_NOTIFICATIONS_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_PROFILE_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_SHARING_GRANTS_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_SHARING_READ
from imbue.system_interface.workspace_api_models import OPERATION_SUGGESTIONS_READ
from imbue.system_interface.workspace_api_models import OPERATION_SUGGESTIONS_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_TIMEZONE_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_DISMISS
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_READ
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_SCHEDULE_CANCEL
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_SCHEDULE_REFRESH
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_SCHEDULE_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_SETTINGS_WRITE
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_SKIP
from imbue.system_interface.workspace_api_models import OPERATION_UPDATE_START
from imbue.system_interface.workspace_api_models import OPERATION_WALLPAPER_READ
from imbue.system_interface.workspace_api_models import ProfileSnapshotRequest
from imbue.system_interface.workspace_api_models import ProfileWrittenResponse
from imbue.system_interface.workspace_api_models import ReplaceGrantsRequest
from imbue.system_interface.workspace_api_models import ShareableApp
from imbue.system_interface.workspace_api_models import SharingStateResponse
from imbue.system_interface.workspace_api_models import SuggestionSettingsRequest
from imbue.system_interface.workspace_api_models import SuggestionSettingsResponse
from imbue.system_interface.workspace_api_models import TimezoneRequest
from imbue.system_interface.workspace_api_models import TimezoneResponse
from imbue.system_interface.workspace_api_models import UpdateChannelVersion
from imbue.system_interface.workspace_api_models import UpdateDismissalsRequest
from imbue.system_interface.workspace_api_models import UpdateDismissedResponse
from imbue.system_interface.workspace_api_models import UpdateOutcomeResponse
from imbue.system_interface.workspace_api_models import UpdateScheduleCancelledResponse
from imbue.system_interface.workspace_api_models import UpdateScheduleRefreshRequest
from imbue.system_interface.workspace_api_models import UpdateScheduleRefreshedResponse
from imbue.system_interface.workspace_api_models import UpdateScheduleRequest
from imbue.system_interface.workspace_api_models import UpdateSettingsModel
from imbue.system_interface.workspace_api_models import UpdateSettingsWrittenResponse
from imbue.system_interface.workspace_api_models import UpdateSkipRequest
from imbue.system_interface.workspace_api_models import UpdateSkippedResponse
from imbue.system_interface.workspace_api_models import UpdateStartAttempt
from imbue.system_interface.workspace_api_models import UpdateStartRequest
from imbue.system_interface.workspace_api_models import UpdateStateResponse
from imbue.system_interface.workspace_api_models import WORKSPACE_COMPATIBILITY
from imbue.system_interface.workspace_api_models import WORKSPACE_OPERATIONS
from imbue.system_interface.workspace_api_models import WORKSPACE_STATUS_SCHEMA
from imbue.system_interface.workspace_api_models import WorkspaceApp
from imbue.system_interface.workspace_api_models import WorkspaceAppsResponse
from imbue.system_interface.workspace_api_models import WorkspaceRouteError
from imbue.system_interface.workspace_api_models import WorkspaceStatusResponse

WORKSPACE_ROUTE_PREFIX: Final[str] = "/api/workspace"
STATUS_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/status"
SHARING_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/sharing"
SHARING_GRANTS_ROUTE: Final[str] = f"{SHARING_ROUTE}/grants"
PROFILE_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/profile"
TIMEZONE_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/timezone"
BACKUPS_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/backups"
BACKUP_DESTINATION_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/destination"
BACKUP_CREDENTIALS_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/credentials"
BACKUP_VERIFICATION_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/verification"
BACKUP_RUNS_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/runs"
BACKUP_SETTINGS_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/settings"
BACKUP_SNAPSHOTS_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/snapshots"
BACKUP_EXPORT_ROUTE: Final[str] = f"{BACKUPS_ROUTE}/export"
# The parameter of the export's fetch that names the export a client reserved.
BACKUP_EXPORT_ID_PARAMETER: Final[str] = "export"
UPDATE_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/update"
UPDATE_START_ROUTE: Final[str] = f"{UPDATE_ROUTE}/start"
UPDATE_SCHEDULE_ROUTE: Final[str] = f"{UPDATE_ROUTE}/schedule"
UPDATE_SKIP_ROUTE: Final[str] = f"{UPDATE_ROUTE}/skip"
UPDATE_DISMISSALS_ROUTE: Final[str] = f"{UPDATE_ROUTE}/dismissals"
UPDATE_SETTINGS_ROUTE: Final[str] = f"{UPDATE_ROUTE}/settings"
SUGGESTIONS_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/suggestions"
CLOUD_CONNECTIONS_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/cloud-connections"
APPS_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/apps"
WALLPAPER_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/wallpaper"
# Its one variable part is spelled as the route table spells it; ``workspace_route_rule`` is Flask's spelling.
CHAT_MESSAGE_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/chats/{{chat_id}}/message"
NOTIFICATIONS_ROUTE: Final[str] = f"{WORKSPACE_ROUTE_PREFIX}/notifications/{{version}}/{{operation}}"

_PREVIEW_REFUSAL_DETAIL: Final[str] = "This is a preview of a proposed change; it cannot change the live workspace."
_CREDENTIALS_OWNER_ONLY_REFUSAL_DETAIL: Final[str] = "Only the workspace's owner may read its backup credentials."
_CLOUD_CONNECTIONS_OWNER_ONLY_REFUSAL_DETAIL: Final[str] = (
    "Only the workspace's owner may read or change its cloud connections setting."
)
_CHAT_MESSAGE_OWNER_ONLY_REFUSAL_DETAIL: Final[str] = (
    "Only the workspace's owner may send a message to a chat through this route."
)

# What the wallpaper is answered under: a browser may keep it for the one user and asks again before each use, so a
# changed wallpaper is seen at once and an unchanged one is not sent twice.
_WALLPAPER_CACHE_CONTROL: Final[str] = "private, no-cache"
_INVALID_UNICODE_REFUSAL_DETAIL: Final[str] = "the request body holds text that is not valid Unicode"
_UNSAFE_FILE_NAME_CHARACTERS: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
_FALLBACK_EXPORT_NAME: Final[str] = "workspace"

_RequestModel = TypeVar("_RequestModel", bound=BaseModel)
_Answer = TypeVar("_Answer")

# Every status a workspace route may answer its error object under.
_ERROR_STATUSES: Final[tuple[int, ...]] = (HTTP_BAD_REQUEST, HTTP_FORBIDDEN, HTTP_CONFLICT, HTTP_INTERNAL_ERROR)


class WorkspaceRouteRefusal(Exception):
    """A workspace route's refusal or failure, answered as its error object under ``status``."""

    def __init__(self, detail: str, code: str, status: int) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status


def _answer_refusal(refusal: WorkspaceRouteRefusal) -> ResponseReturnValue:
    return model_response(WorkspaceRouteError(detail=refusal.detail, code=refusal.code), refusal.status)


def _workspace_root() -> Path:
    return get_state().shell.repo_root


def _admit(is_changing_the_workspace: bool) -> None:
    """What every workspace route does first: read the requester's identity (a header that does not parse is a 400),
    and refuse, in a preview shell, a route that would change the live workspace."""
    request_identity()
    if is_changing_the_workspace and get_state().is_preview:
        raise WorkspaceRouteRefusal(_PREVIEW_REFUSAL_DETAIL, CODE_PREVIEW, HTTP_FORBIDDEN)


def _require_owner(refusal_detail: str) -> None:
    """Refuse anyone but the workspace's owner with 403 OWNER_ONLY: a visitor, whatever their grant, and a visiting
    agent."""
    identity = request_identity()
    if not identity.owner or identity.agent_id is not None:
        raise WorkspaceRouteRefusal(refusal_detail, CODE_OWNER_ONLY, HTTP_FORBIDDEN)


def _body(model: type[_RequestModel]) -> _RequestModel:
    """The request's body as ``model``; a body of another shape, or one holding text that is not valid Unicode,
    is refused with the routes' own error object."""
    try:
        body = parse_request_body(model)
    except InvalidRequestBodyError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_INVALID_REQUEST, HTTP_BAD_REQUEST) from e
    # JSON can spell a lone surrogate ("\ud800"), which no file takes. Refused before a route acts: a write that
    # fails on one would leave whatever the route had already written.
    try:
        json.dumps(request.get_json(force=True, silent=True), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as e:
        raise WorkspaceRouteRefusal(_INVALID_UNICODE_REFUSAL_DETAIL, CODE_INVALID_REQUEST, HTTP_BAD_REQUEST) from e
    return body


def _backup_destination_body() -> BackupDestinationRequest:
    """The body of a request that names a backup destination; one of another shape is refused in the backup
    setup's own words, which leave out a variable's name that is no name: a line typed ``NAME: value`` arrives
    as a name that holds the value."""
    try:
        return parse_request_body(BackupDestinationRequest)
    except InvalidRequestBodyError as e:
        problems = e.__cause__
        detail = describe_request_problems(problems) if isinstance(problems, ValidationError) else str(e)
        raise WorkspaceRouteRefusal(detail, CODE_INVALID_REQUEST, HTTP_BAD_REQUEST) from None


def _run_in_background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="workspace-route-work").start()


# The status


def workspace_status() -> ResponseReturnValue:
    """What this workspace serves: the version of its checkout, the name of every operation it has a route for,
    the template's compatibility number, and how its initial data stands.

    A client asks before the first operation it sends a workspace, and calls a route only for an operation named
    here. A preview shell names none: it serves a copy, and cannot change the live workspace. A client that reads
    a compatibility number higher than it knows opens the workspace and does nothing else inside it.

    ``initial_data`` says whether the workspace's boot applied the document it was handed when it was created:
    ``NONE`` (it found none and has applied none), ``APPLIED`` with when, or ``FAILED`` with why, in which case
    the next start of the workspace's services tries the parts that were refused again, and writes no part a
    second time. Whoever creates a workspace waits for ``APPLIED``.
    """
    _admit(is_changing_the_workspace=False)
    workspace_root = _workspace_root()
    return model_response(
        WorkspaceStatusResponse(
            schema=WORKSPACE_STATUS_SCHEMA,
            template_ref=read_template_ref(workspace_root),
            operations=() if get_state().is_preview else WORKSPACE_OPERATIONS,
            compatibility=WORKSPACE_COMPATIBILITY,
            initial_data=read_initial_data_status(workspace_root),
        )
    )


# Sharing


def _grant_list_model(grant_list: GrantList) -> GrantListModel:
    return GrantListModel(
        users=tuple(sorted(grant_list.users)),
        emails=tuple(sorted(grant_list.emails)),
        email_domains=tuple(sorted(grant_list.email_domains)),
    )


def _grants_document_model(grants: Grants) -> GrantsDocumentModel:
    return GrantsDocumentModel.model_validate(
        {
            "workspace": _grant_list_model(grants.workspace),
            GRANTS_PER_APP_KEY: {
                name: _grant_list_model(grant_list) for name, grant_list in grant_lists_by_app(grants).items()
            },
        }
    )


def _grant_entries(grant_list: GrantListModel) -> GrantEntries:
    return grant_entries(grant_list.users, grant_list.emails, grant_list.email_domains)


def _shareable_rows() -> list[RegistryRow]:
    """The registered apps that are not internal, in the registry's order."""
    return [entry.row for entry in get_state().shell.inventory.entries() if not entry.row.internal]


def _shareable_app(row: RegistryRow) -> ShareableApp:
    return ShareableApp(
        name=str(row.name), label=row.label, display_name=str(row.display_name or ""), is_system=row.system
    )


def read_sharing() -> ResponseReturnValue:
    """Whether the workspace holds share materials, its grants, and the apps that can be shared by themselves:
    what a client reads before every edit of who the workspace is shared with.

    The apps are the registered ones that are not internal, each with its name, its origin label and the name a
    person reads for it.
    """
    _admit(is_changing_the_workspace=False)
    state = read_sharing_state(_workspace_root())
    return model_response(
        SharingStateResponse(
            is_shared=state.is_shared,
            grants=_grants_document_model(state.grants) if state.grants is not None else None,
            grants_error=GRANTS_ERROR_UNREADABLE if state.is_grants_unreadable else "",
            shareable_apps=tuple(_shareable_app(row) for row in _shareable_rows()),
            grants_revision=state.grants_revision,
        )
    )


def replace_sharing_grants() -> ResponseReturnValue:
    """Replace the grants, and the identities beside them, and answer the document as stored.

    The document's shape is checked (an entry is empty, repeated, or not an email address or a domain), never who
    an account may share with, which is the caller's to decide. The value of an entry the stored document already
    holds is not checked. A document refused changes no file.

    A request that names the revision its document was built on is refused, with the grants as they now stand,
    when another writer has changed them since: the caller makes its change to those and saves again.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(ReplaceGrantsRequest)
    workspace_root = _workspace_root()
    state = read_sharing_state(workspace_root)
    if state.is_grants_unreadable:
        raise WorkspaceRouteRefusal(
            "The grants file is there and cannot be read, so it was not replaced.",
            CODE_GRANTS_UNREADABLE,
            HTTP_INTERNAL_ERROR,
        )
    entries = grants_entries(
        _grant_entries(body.grants.workspace),
        {name: _grant_entries(grant_list) for name, grant_list in body.grants.apps.items()},
    )
    refusals = grant_shape_refusals(entries, state.grants)
    if refusals:
        return model_response(
            InvalidGrantsError(
                detail="The grants document carries entries that cannot be granted.",
                code=CODE_INVALID_GRANTS,
                refusals=tuple(
                    GrantRefusalEntry(
                        scope=refusal.scope, kind=refusal.kind, value=refusal.value, message=refusal.message
                    )
                    for refusal in refusals
                ),
            ),
            HTTP_BAD_REQUEST,
        )
    grants = normalized_grants(entries)
    identities = {
        user_id: GrantedIdentityEntry(email=identity.email, display_name=identity.display_name)
        for user_id, identity in body.identities.items()
    }
    try:
        revision = replace_grants(workspace_root, grants, identities, body.expected_revision)
    except GrantsMovedError as e:
        logger.info("Refused a save of the workspace's grants built on a revision they have moved from")
        return model_response(
            MovedGrantsError(
                detail="The grants changed after they were read, so this save was not written.",
                code=CODE_GRANTS_MOVED,
                grants=_grants_document_model(e.state.grants) if e.state.grants is not None else None,
                grants_revision=e.state.grants_revision,
            ),
            HTTP_CONFLICT,
        )
    except OSError as e:
        logger.opt(exception=e).error("Could not write the workspace's grants")
        raise WorkspaceRouteRefusal(
            f"The grants could not be written: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e
    logger.info("Replaced the workspace's grants ({} app scopes)", len(body.grants.apps))
    return model_response(GrantsStoredResponse(grants=_grants_document_model(grants), grants_revision=revision))


# The profile snapshot and the timezone


def write_profile() -> ResponseReturnValue:
    """Write the profile snapshot a client materialized from the workspace's account, as it is.

    A snapshot of a format newer than this template knows is written all the same. One that equals the stored
    snapshot apart from when it was written leaves the file alone and answers ``is_written`` false, so a client
    that sends the snapshot whenever it opens the workspace announces no change that did not happen. The shell
    tells its pages when the keybindings in it change.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(ProfileSnapshotRequest)
    try:
        is_written = write_workspace_profile_snapshot(_workspace_root(), body.model_dump(mode="json"))
    except InvalidProfileSnapshotError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_INVALID_PROFILE, HTTP_BAD_REQUEST) from e
    except ProfileWriteError as e:
        logger.opt(exception=e).error("Could not write the profile snapshot")
        raise WorkspaceRouteRefusal(str(e), CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR) from e
    return model_response(ProfileWrittenResponse(is_written=is_written))


def write_timezone() -> ResponseReturnValue:
    """Record the user's timezone, by default only when none is recorded, and answer the zone now on record.

    The zone is applied when the container next boots.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(TimezoneRequest)
    workspace_root = _workspace_root()
    try:
        is_written = write_user_timezone(workspace_root, body.zone, body.is_replacing)
    except InvalidTimezoneError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_INVALID_TIMEZONE, HTTP_BAD_REQUEST) from e
    except ProfileWriteError as e:
        logger.opt(exception=e).error("Could not write the user timezone")
        raise WorkspaceRouteRefusal(str(e), CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR) from e
    return model_response(TimezoneResponse(zone=read_user_timezone(workspace_root), is_written=is_written))


# Backups


def _backup_state() -> BackupState:
    return read_backup_state(
        _workspace_root(),
        lease_path=get_state().backup_lease_path,
        now=time.time(),
        workspace_id=workspace_id_from_environment(os.environ),
        events_directory=backup_events_directory(os.environ),
    )


def read_backups() -> ResponseReturnValue:
    """Everything a client reads about the workspace's backups: where they go, how the setup of that destination
    stands (with what failed and when the workspace tries again), whether restic.env is in place, the
    verification flag, the repository, the digest of the credentials in use, who holds the backup lease, how the
    backup runs stand (whether one is running, when the last succeeded, why they are failing), and how often
    they run."""
    _admit(is_changing_the_workspace=False)
    return model_response(_backup_state())


def write_backup_destination() -> ResponseReturnValue:
    """Name where the workspace's backups go, with the storage that destination needs where the client has some.

    The workspace sets the destination up itself: it makes the repository's password, initialises the repository,
    installs restic.env, and tries again when that fails. Answers the backup state, under 202 when the request
    left the workspace something to do and under 200 when it did not: a request for what the workspace already
    holds changes nothing. A destination named with no storage is set up from what the workspace kept for it,
    and awaits storage when it kept none. Storage offered for the repository already in use is taken only once
    the workspace finds that the storage refuses what it holds. NONE moves restic.env aside and keeps it.

    A request that would change something while another backup operation runs (a restore, an update of the
    backup service, a migration of the backup store) is refused with 409 BACKUP_OPERATION_RUNNING, naming who
    holds the backup lease. The workspace's own setup holding it refuses nothing: the request replaces what the
    setup was asked. A destination the workspace does not know, and a password among the variables of the user's
    own storage, are refused with 400 INVALID_DESTINATION.
    """
    _admit(is_changing_the_workspace=True)
    body = _backup_destination_body()
    try:
        outcome = request_backup_destination(
            _workspace_root(),
            # Dumped to Python's own values, which keeps each secret as it was sent; a JSON dump would mask them.
            body.model_dump(),
            lease_path=get_state().backup_lease_path,
            now=time.time(),
            workspace_id=workspace_id_from_environment(os.environ),
            events_directory=backup_events_directory(os.environ),
        )
    except InvalidBackupDestinationError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_INVALID_DESTINATION, HTTP_BAD_REQUEST) from e
    except BackupOperationRunningError as e:
        return model_response(
            BackupOperationRunningRefusal(
                detail=str(e),
                code=CODE_BACKUP_OPERATION_RUNNING,
                lease=BackupLeaseHolder(
                    holder=e.lease.holder, taken_at=e.lease.taken_at, expires_at=e.lease.expires_at
                ),
            ),
            HTTP_CONFLICT,
        )
    except OSError as e:
        # No traceback: its frames hold the storage credentials.
        logger.error("Could not record the backup destination: {}", e)
        raise WorkspaceRouteRefusal(
            f"The backup destination could not be recorded: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e
    logger.info(
        "Asked for the backup destination {}; the setup is {}",
        outcome.state.destination.value,
        outcome.state.setup.state.value,
    )
    return model_response(outcome.state, HTTP_ACCEPTED if outcome.is_setup_begun else HTTP_OK)


def read_backup_credentials_of_workspace() -> ResponseReturnValue:
    """The whole text of the restic.env in use and its digest, both '' when there is none, to the owner alone.

    The workspace makes the repository's password, so this is how an owner's client comes to hold a copy of it:
    it reads the credentials when the digest the backup state answers differs from its own copy's. Anyone but the
    owner is refused with 403 OWNER_ONLY.
    """
    _admit(is_changing_the_workspace=False)
    _require_owner(_CREDENTIALS_OWNER_ONLY_REFUSAL_DETAIL)
    response = model_response(read_backup_credentials(_workspace_root()))
    # The body is the repository's password and the storage's credentials, which no cache may keep.
    response.headers["Cache-Control"] = "no-store"
    return response


def write_backup_verification() -> ResponseReturnValue:
    """Turn backup verification on or off for this workspace, and answer the value now set."""
    _admit(is_changing_the_workspace=True)
    body = _body(BackupVerificationModel)
    workspace_root = _workspace_root()
    try:
        write_verification_disabled(workspace_root, is_disabled=not body.is_enabled)
    except OSError as e:
        logger.opt(exception=e).error("Could not write the backup verification flag")
        raise WorkspaceRouteRefusal(
            f"The backup verification flag could not be written: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e
    return model_response(BackupVerificationModel(is_enabled=not read_verification_disabled(workspace_root)))


def start_backup_run() -> ResponseReturnValue:
    """Ask the backup service for a backup now, and answer the backup state under 202.

    The route does not wait for the backup: the service takes the request within seconds, and a backup already
    in flight is followed by another, so the one after the request holds what the workspace held when it was
    made. How it ended is read from the backup state. A workspace with no restic.env in place is refused with
    409 BACKUPS_NOT_CONFIGURED.
    """
    _admit(is_changing_the_workspace=True)
    try:
        ask_for_backup_run(_workspace_root(), time.time())
    except BackupsNotConfiguredError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_BACKUPS_NOT_CONFIGURED, HTTP_CONFLICT) from e
    except OSError as e:
        logger.opt(exception=e).error("Could not ask the backup service for a backup")
        raise WorkspaceRouteRefusal(
            f"The backup could not be asked for: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e
    return model_response(_backup_state(), HTTP_ACCEPTED)


def write_backup_settings() -> ResponseReturnValue:
    """Set how often the backup service starts a backup, and answer the backup state.

    The interval is from 15 minutes to 7 days; any other is refused with 400 INVALID_SETTINGS. The write
    replaces one line of the workspace's backup config and keeps every other, and starts a backup, as any
    change to that file does.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(BackupSettingsRequest)
    try:
        write_backup_interval(_workspace_root(), body.interval_seconds)
    except InvalidBackupSettingsError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_INVALID_SETTINGS, HTTP_BAD_REQUEST) from e
    except OSError as e:
        logger.opt(exception=e).error("Could not write the backup settings")
        raise WorkspaceRouteRefusal(
            f"The backup settings could not be written: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e
    return model_response(_backup_state())


def read_backup_snapshots() -> ResponseReturnValue:
    """The backups at the destination in use, newest first, every one of them.

    The workspace lists them with its own credentials. The listing is kept and answered again until the
    credentials change, a backup ends, or ten minutes pass. A workspace with no restic.env in place is refused
    with 409 BACKUPS_NOT_CONFIGURED, and a repository that could not be listed with 409 SNAPSHOTS_UNAVAILABLE,
    which says what restic said.
    """
    _admit(is_changing_the_workspace=False)
    try:
        snapshots = get_state().backup_snapshots.list_snapshots(
            _workspace_root(), backup_events_directory(os.environ), time.time()
        )
    except BackupsNotConfiguredError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_BACKUPS_NOT_CONFIGURED, HTTP_CONFLICT) from e
    except SnapshotsUnavailableError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_SNAPSHOTS_UNAVAILABLE, HTTP_CONFLICT) from e
    return model_response(BackupSnapshotsResponse(snapshots=snapshots))


def start_backup_export() -> ResponseReturnValue:
    """Reserve the download of one backup, and answer where to fetch it.

    A download is a navigation, whose refusal a page cannot read, so a client asks here first and is refused in
    words it can show, each under 409: UNKNOWN_SNAPSHOT for a backup the repository does not hold,
    BACKUPS_NOT_CONFIGURED, SNAPSHOTS_UNAVAILABLE for a repository that could not be listed, EXPORT_RUNNING while
    another export is reserved or running, BACKUP_OPERATION_RUNNING while a restore or another of the desktop's
    programs holds the backup lease, and NO_ROOM_TO_EXPORT when the scratch space has too little room. The
    reserved export is fetched once, within a minute, at the address this answers. A preview is refused, since
    reserving clears the scratch space it shares with the live shell, from under a download that shell runs.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(BackupExportRequest)
    state = get_state()
    try:
        snapshot = state.backup_snapshots.find_snapshot(
            _workspace_root(), backup_events_directory(os.environ), time.time(), body.snapshot_id
        )
    except BackupsNotConfiguredError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_BACKUPS_NOT_CONFIGURED, HTTP_CONFLICT) from e
    except SnapshotsUnavailableError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_SNAPSHOTS_UNAVAILABLE, HTTP_CONFLICT) from e
    except UnknownSnapshotError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_UNKNOWN_SNAPSHOT, HTTP_CONFLICT) from e
    # Finding the backup may have listed the repository, which can take most of a minute: the minute a reserved
    # export is fetched within starts once that is done.
    now = time.time()
    lease = read_lease(state.backup_lease_path, now)
    if lease is not None and lease.holder != HOLDER_SETUP:
        return model_response(
            BackupOperationRunningRefusal(
                detail=f"A backup operation is running ({lease.holder}); a backup cannot be downloaded until it ends.",
                code=CODE_BACKUP_OPERATION_RUNNING,
                lease=BackupLeaseHolder(holder=lease.holder, taken_at=lease.taken_at, expires_at=lease.expires_at),
            ),
            HTTP_CONFLICT,
        )
    try:
        reservation = state.backup_exports.reserve(snapshot, now)
    except ExportRunningError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_EXPORT_RUNNING, HTTP_CONFLICT) from e
    except NoRoomToExportError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_NO_ROOM_TO_EXPORT, HTTP_CONFLICT) from e
    return model_response(
        BackupExportReserved(
            export_id=reservation.export_id,
            path=f"{BACKUP_EXPORT_ROUTE}?{urlencode({BACKUP_EXPORT_ID_PARAMETER: reservation.export_id})}",
            total_size_bytes=snapshot.total_size_bytes,
        ),
        HTTP_CREATED,
    )


def _export_file_name(snapshot_time: str) -> str:
    """The name a downloaded backup is saved under: the workspace's name and when the backup was taken."""
    name = _UNSAFE_FILE_NAME_CHARACTERS.sub("-", get_state().workspace_name.resolve()).strip("-.")
    taken_at = parse_iso_timestamp(snapshot_time)
    stamp = taken_at.strftime("%Y%m%dT%H%M%SZ") if taken_at is not None else "undated"
    return f"{name or _FALLBACK_EXPORT_NAME}-backup-{stamp}.zip"


def read_backup_export() -> ResponseReturnValue:
    """One backup as a zip, streamed while the workspace builds it, for the export a client reserved.

    The workspace restores the backup a batch at a time into scratch space outside every backup and adds each
    batch to the zip, so it never holds a whole backup on disk. The answer is an attachment with no length,
    since the zip's size is not known before it is built; one that fails part of the way ends unfinished, which
    a browser reports as a failed download. An export that was never reserved, was already fetched, or was
    reserved more than a minute ago is a 404 UNKNOWN_EXPORT.
    """
    _admit(is_changing_the_workspace=False)
    state = get_state()
    try:
        reservation = state.backup_exports.take(request.args.get(BACKUP_EXPORT_ID_PARAMETER, ""), time.time())
    except UnknownExportError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_UNKNOWN_EXPORT, HTTP_NOT_FOUND) from e
    stream = state.backup_exports.stream(reservation, _export_environment())
    response = Response(stream, mimetype="application/zip")
    response.headers["Content-Disposition"] = f'attachment; filename="{_export_file_name(reservation.snapshot.time)}"'
    # The body holds the workspace's secrets, the repository's own password among them, which no cache may keep.
    response.headers["Cache-Control"] = "no-store"
    return response


def _export_environment() -> dict[str, str]:
    """The variables restic is run with for an export; none when the credentials went away since it was
    reserved, which restic then says in its own words."""
    try:
        return read_restic_credentials(_workspace_root()).env_values
    except BackupsNotConfiguredError:
        return {}


# Updates


def _require_workspace_root_as_working_directory() -> None:
    """The update library acts on the workspace at the working directory, as the dispatcher does under cron, which
    is where supervisord runs the shell; a shell run from anywhere else must not write another tree's state."""
    if Path.cwd().resolve() != _workspace_root().resolve():
        raise WorkspaceRouteRefusal(
            "The shell is not running from the workspace's root, so it cannot act on the workspace's updates.",
            CODE_NOT_AT_WORKSPACE_ROOT,
            HTTP_INTERNAL_ERROR,
        )


def _changing_update_state(change: Callable[[], _Answer]) -> _Answer:
    """What ``change`` answers; one that could not write the workspace's update state is refused with the routes'
    own error object."""
    try:
        return change()
    except OSError as e:
        logger.opt(exception=e).error("Could not change the workspace's update state")
        raise WorkspaceRouteRefusal(
            f"The workspace's update state could not be changed: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e


def _observed_agents_reader() -> AgentsReader:
    events_path = str(get_state().shell.avatar_status.events_path)
    return lambda: read_observed_agents(events_path, time.time())


def _update_state() -> UpdateStateResponse:
    """The workspace's updates as they stand now: what the read answers, and what every write answers with, so
    that a client shows what its request left without reading again."""
    agent_environment = AgentEnvironment()
    workspace_root = _workspace_root()
    state = read_update_state(
        now=time.time(),
        proc_root=PROC_ROOT,
        live_cron_dir=str(get_state().live_cron_directory),
        agent_environment=agent_environment,
        read_agents=_observed_agents_reader(),
        read_busy_agents=lambda: busy_agents(agent_environment),
        read_installed_ref=lambda: read_template_ref(workspace_root),
    ).document()
    channel_version = state["channel_version"]
    last_start = state["last_start"]
    return UpdateStateResponse.model_validate(
        {
            **state,
            "channel_version": UpdateChannelVersion.model_validate(
                {key: value for key, value in channel_version.items() if key in UpdateChannelVersion.model_fields}
            )
            if isinstance(channel_version, dict)
            else None,
            "last_start": UpdateStartAttempt.model_validate(
                {key: value for key, value in last_start.items() if key in UpdateStartAttempt.model_fields}
            )
            if isinstance(last_start, dict)
            else None,
        }
    )


def _outcome_response(answer: dict[str, object]) -> UpdateOutcomeResponse:
    return UpdateOutcomeResponse(
        outcome=str(answer["outcome"]),
        detail=str(answer.get("detail") or ""),
        attempt_id=str(answer.get("attempt_id") or ""),
        state=_update_state(),
    )


def _window_of(body: UpdateScheduleRefreshRequest) -> tuple[int, int] | None:
    """The window a request named, or None when it left the window to the workspace; a request that names half
    of one is refused."""
    if body.window_start_minute_utc is None and body.window_length_minutes is None:
        return None
    if body.window_start_minute_utc is None or body.window_length_minutes is None:
        raise WorkspaceRouteRefusal(
            "window_start_minute_utc and window_length_minutes come together, or not at all.",
            CODE_INVALID_REQUEST,
            HTTP_BAD_REQUEST,
        )
    return body.window_start_minute_utc, body.window_length_minutes


def write_update_settings_of_workspace() -> ResponseReturnValue:
    """Store the update settings: the release channel the workspace follows, where that channel's file is read
    from, whether the workspace arms its own updates, and the hours of the owner's day one may start in.

    Answers the workspace's updates as the write left them, whose ``settings`` are the settings as stored. The
    dispatcher reads them every minute: it reads the channel's version at most once an hour, and while arming is
    on it arms an update to that version by itself. The hours are read in the timezone the workspace records, and
    in UTC when it records none.

    The workspace's own answer on arming and its own hours win over the account's. A request that leaves one of
    those three out keeps the stored value, and one that sends null clears it.

    The cron line that runs the dispatcher is written again too, so that it runs this workspace's own.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(UpdateSettingsModel)
    _require_workspace_root_as_working_directory()
    try:
        take_update_settings(body.model_dump(exclude_unset=True))
    except InvalidUpdateSettingsError as e:
        raise WorkspaceRouteRefusal(str(e), CODE_INVALID_UPDATE_SETTINGS, HTTP_BAD_REQUEST) from e
    except OSError as e:
        logger.opt(exception=e).error("Could not write the update settings")
        raise WorkspaceRouteRefusal(
            f"The update settings could not be written: {e}", CODE_WRITE_FAILED, HTTP_INTERNAL_ERROR
        ) from e
    # CLEANUP: drop this once no supported desktop ships a dispatcher of its own. Such a desktop points the
    # cron line at the one it ships, which arms nothing by itself, and nothing else puts this workspace's
    # own back before the next boot. The settings are stored whether or not the line could be written.
    try:
        install_cron_entry(str(get_state().live_cron_directory))
    except OSError as e:
        logger.warning("Could not write the update dispatcher's cron line: {}", e)
    return model_response(UpdateSettingsWrittenResponse(state=_update_state()))


def read_update() -> ResponseReturnValue:
    """What the workspace's update is doing, and what a client compares to tell whether one is on offer.

    The workspace works the answer out when asked, from its own files, its own agents and its own clock: whether
    a run is starting, under way, waiting on the user, applying, finishing or stalled, the run itself with what
    the user dismissed of it already left out, a start that made no chat, the armed schedule, whether an account
    needs signing in, and what a client may ask next. Beside that it answers the version of the checkout, the
    update settings, and the version the settings' release channel is on as the workspace last read it.

    Nothing in the workspace changes, and the feed is not read. Every write of the update routes answers the same
    document under ``state``, as the write left it.
    """
    _admit(is_changing_the_workspace=False)
    _require_workspace_root_as_working_directory()
    return model_response(_update_state())


def start_update_now() -> ResponseReturnValue:
    """Start an update now.

    The quick checks come first (the update-self skill is there, an account is signed in, no update is running or
    about to), and one that fails is answered 200 with its outcome. Otherwise the update's chat begins to be
    created and the answer is 202 with the outcome STARTING and an attempt id. The state then reads STARTING until
    the chat is made, and a start that made none is its ``start_failure``, under that attempt id.

    A request that names no ``ceiling`` updates to the version the workspace's release channel is on, and is
    answered NO_CHANNEL_VERSION when the workspace has read none and the user named none.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(UpdateStartRequest)
    _require_workspace_root_as_working_directory()
    answer = _changing_update_state(
        lambda: start_update(
            ceiling=body.ceiling,
            override_ref=body.override_ref,
            is_backup_configured=body.is_backup_configured,
            now=time.time(),
            live_cron_dir=str(get_state().live_cron_directory),
            proc_root=PROC_ROOT,
            agent_environment=AgentEnvironment(),
            read_agents=_observed_agents_reader(),
            run_in_background=_run_in_background,
            clock=time.time,
            fetch_channel_file=get_state().channel_file_fetcher,
        )
    )
    logger.info(
        "Asked to start an update to {}: {}",
        body.override_ref or body.ceiling or "the channel's version",
        answer.get("outcome"),
    )
    response = _outcome_response(answer)
    return model_response(response, HTTP_ACCEPTED if response.outcome == OUTCOME_STARTING else HTTP_OK)


def arm_update_schedule() -> ResponseReturnValue:
    """Arm the schedule: a scheduled update starts inside the window, by the dispatcher cron runs every minute.

    Answers the outcome (ARMED, or why not: NO_CRON, TOO_OLD_TO_UPDATE, NEEDS_SIGN_IN) and the workspace's updates
    as the request left them. Arming again starts the dispatcher's record of earlier attempts over.

    A value the request leaves out is the workspace's own, which the dispatcher then keeps current in the
    schedule: the version its release channel is on (NO_CHANNEL_VERSION when it has read none and the user named
    none), the window of its update settings (NO_UPDATE_SETTINGS when it holds none), and whether it holds backup
    credentials.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(UpdateScheduleRequest)
    window = _window_of(body)
    _require_workspace_root_as_working_directory()
    answer = _changing_update_state(
        lambda: arm_schedule(
            ceiling=body.ceiling,
            override_ref=body.override_ref,
            window_start_minute_utc=window[0] if window is not None else None,
            window_length_minutes=window[1] if window is not None else None,
            is_backup_configured=body.is_backup_configured,
            is_auto_armed=body.is_auto_armed,
            is_armed_schedule_kept=False,
            now=time.time(),
            live_cron_dir=str(get_state().live_cron_directory),
            agent_environment=AgentEnvironment(),
            fetch_channel_file=get_state().channel_file_fetcher,
        )
    )
    logger.info("Asked to arm an update schedule: {}", answer.get("outcome"))
    return model_response(_outcome_response(answer))


def refresh_update_schedule() -> ResponseReturnValue:
    """Rewrite the client's own values in an armed schedule (the ceiling, the window, whether backups are
    configured), and nothing when none is armed. The version the user typed and the dispatcher's record stay.

    A value the request leaves out is rewritten with the workspace's own, and left as it is where the workspace
    has none.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(UpdateScheduleRefreshRequest)
    window = _window_of(body)
    _require_workspace_root_as_working_directory()
    answer = _changing_update_state(
        lambda: refresh_schedule(
            ceiling=body.ceiling,
            window_start_minute_utc=window[0] if window is not None else None,
            window_length_minutes=window[1] if window is not None else None,
            is_backup_configured=body.is_backup_configured,
            now=time.time(),
            live_cron_dir=str(get_state().live_cron_directory),
            fetch_channel_file=get_state().channel_file_fetcher,
        )
    )
    return model_response(UpdateScheduleRefreshedResponse(is_armed=answer["is_armed"] is True, state=_update_state()))


def cancel_update_schedule() -> ResponseReturnValue:
    """Cancel the schedule, and answer whether there was one."""
    _admit(is_changing_the_workspace=True)
    _require_workspace_root_as_working_directory()
    answer = _changing_update_state(cancel_schedule)
    return model_response(
        UpdateScheduleCancelledResponse(is_cancelled=answer["is_cancelled"] is True, state=_update_state())
    )


def skip_update() -> ResponseReturnValue:
    """Cancel the schedule and record a version as skipped for this workspace; of two skips the later is kept."""
    _admit(is_changing_the_workspace=True)
    body = _body(UpdateSkipRequest)
    _require_workspace_root_as_working_directory()
    answer = _changing_update_state(lambda: skip_target(target_ref=body.target_ref, skipped_at=body.skipped_at))
    return model_response(UpdateSkippedResponse(is_cancelled=answer["is_cancelled"] is True, state=_update_state()))


def _record_dismissals(body: UpdateDismissalsRequest) -> None:
    record_dismissals(note_run_started_at=body.note_run_started_at, outcome_run_started_at=body.outcome_run_started_at)
    if body.start_failure_attempt_id is not None:
        dismiss_start_failure(body.start_failure_attempt_id)


def dismiss_update() -> ResponseReturnValue:
    """Record what the user put away, so that no client shows it again: a run's note or its outcome, by the run's
    start (a later run's start covers an earlier one's), or a start that made no chat, by its attempt."""
    _admit(is_changing_the_workspace=True)
    body = _body(UpdateDismissalsRequest)
    _require_workspace_root_as_working_directory()
    _changing_update_state(lambda: _record_dismissals(body))
    return model_response(UpdateDismissedResponse(state=_update_state()))


# Suggestions


def _suggestions_unavailable(error: SuggestionSettingsUnavailableError) -> WorkspaceRouteRefusal:
    return WorkspaceRouteRefusal(str(error), CODE_SUGGESTIONS_UNAVAILABLE, HTTP_SERVICE_UNAVAILABLE)


def _suggestions_unsupported(error: SuggestionSettingsUnsupportedError) -> WorkspaceRouteRefusal:
    return WorkspaceRouteRefusal(str(error), CODE_SUGGESTIONS_UNSUPPORTED, HTTP_NOT_IMPLEMENTED)


def read_suggestions() -> ResponseReturnValue:
    """The workspace's two suggestion switches: whether suggested replies are offered under an agent's reply, and
    whether things to try are offered on a chat with no message yet.

    The switches are the settings of one of the workspace's apps, and the read is passed to it. When that app is
    not running or does not answer, the answer is 503 SUGGESTIONS_UNAVAILABLE, and asking again later is right.
    When no app of the workspace holds switches that can be read here, which is an app from before it could, the
    answer is 501 SUGGESTIONS_UNSUPPORTED.
    """
    _admit(is_changing_the_workspace=False)
    try:
        switches = read_suggestion_switches(get_state().shell.inventory.entries())
    except SuggestionSettingsUnavailableError as e:
        raise _suggestions_unavailable(e) from e
    except SuggestionSettingsUnsupportedError as e:
        raise _suggestions_unsupported(e) from e
    return model_response(SuggestionSettingsResponse.model_validate(switches))


def write_suggestions() -> ResponseReturnValue:
    """Change the suggestion switches the request names, leave one it does not name, and answer both.

    The write is passed to the app that holds the switches, which tells its own open pages of the change. It is
    refused as the read is: 503 SUGGESTIONS_UNAVAILABLE, or 501 SUGGESTIONS_UNSUPPORTED.
    """
    _admit(is_changing_the_workspace=True)
    body = _body(SuggestionSettingsRequest)
    changes = {name: value for name, value in body.model_dump().items() if value is not None}
    try:
        switches = change_suggestion_switches(get_state().shell.inventory.entries(), changes)
    except SuggestionSettingsUnavailableError as e:
        raise _suggestions_unavailable(e) from e
    except SuggestionSettingsUnsupportedError as e:
        raise _suggestions_unsupported(e) from e
    if changes:
        logger.info("Changed the suggestion switches {}", sorted(changes))
    return model_response(SuggestionSettingsResponse.model_validate(switches))


# Cloud connections


def _cloud_connections_refusal(
    error: CloudConnectionsUnavailableError | CloudConnectionsUnsupportedError,
) -> WorkspaceRouteRefusal:
    match error:
        case CloudConnectionsUnavailableError():
            return WorkspaceRouteRefusal(str(error), CODE_CLOUD_CONNECTIONS_UNAVAILABLE, HTTP_SERVICE_UNAVAILABLE)
        case CloudConnectionsUnsupportedError():
            return WorkspaceRouteRefusal(str(error), CODE_CLOUD_CONNECTIONS_UNSUPPORTED, HTTP_NOT_IMPLEMENTED)


def read_cloud_connections_setting() -> ResponseReturnValue:
    """Whether the workspace's agents load their provider accounts' cloud connections: the third-party services
    connected on the provider's own side, which reach a service without the permissions granted in the workspace.

    For the owner alone: anyone else is refused with 403 OWNER_ONLY. The setting is held
    by one of the workspace's apps, and the read is passed to it. When that app is not running or does not answer,
    the answer is 503 CLOUD_CONNECTIONS_UNAVAILABLE, and asking again later is right. When no app of the workspace
    holds a setting that can be read here, which is an app from before it could, the answer is 501
    CLOUD_CONNECTIONS_UNSUPPORTED.
    """
    _admit(is_changing_the_workspace=False)
    _require_owner(_CLOUD_CONNECTIONS_OWNER_ONLY_REFUSAL_DETAIL)
    try:
        is_enabled = read_cloud_connections(get_state().shell.inventory.entries())
    except (CloudConnectionsUnavailableError, CloudConnectionsUnsupportedError) as e:
        raise _cloud_connections_refusal(e) from e
    return model_response(CloudConnectionsResponse(is_enabled=is_enabled))


def write_cloud_connections_setting() -> ResponseReturnValue:
    """Turn the workspace's cloud connections on or off, and answer the setting as it then stands.

    Either holds for every agent that starts from then on; no agent is restarted, so one that is running keeps what
    it started with until it next starts. Turned off, no permission request offers the connections. For the owner
    alone, and passed to the app that holds the setting, so it is refused as the read is: 403 OWNER_ONLY, 503
    CLOUD_CONNECTIONS_UNAVAILABLE, or 501 CLOUD_CONNECTIONS_UNSUPPORTED.
    """
    _admit(is_changing_the_workspace=True)
    _require_owner(_CLOUD_CONNECTIONS_OWNER_ONLY_REFUSAL_DETAIL)
    body = _body(CloudConnectionsRequest)
    try:
        is_enabled = change_cloud_connections(get_state().shell.inventory.entries(), body.is_enabled)
    except (CloudConnectionsUnavailableError, CloudConnectionsUnsupportedError) as e:
        raise _cloud_connections_refusal(e) from e
    logger.info("Turned the workspace's cloud connections {}", "on" if body.is_enabled else "off")
    return model_response(CloudConnectionsResponse(is_enabled=is_enabled))


# A message for a chat

# The statuses the chat app's send route takes a message under and refuses one under, each of which is passed back
# with the chat app's own body. An answer under any other is not that route's.
_CHAT_MESSAGE_TAKEN_STATUSES: Final[tuple[int, ...]] = (HTTP_OK, HTTP_ACCEPTED)
_CHAT_MESSAGE_REFUSED_STATUSES: Final[tuple[int, ...]] = (
    HTTP_BAD_REQUEST,
    HTTP_NOT_FOUND,
    HTTP_CONFLICT,
    HTTP_INTERNAL_ERROR,
    HTTP_SERVICE_UNAVAILABLE,
)


def _chat_unavailable(detail: str) -> WorkspaceRouteRefusal:
    return WorkspaceRouteRefusal(detail, CODE_CHAT_UNAVAILABLE, HTTP_SERVICE_UNAVAILABLE)


def send_chat_message(chat_id: str) -> ResponseReturnValue:
    """Send a message to one of the workspace's chats, as the workspace's owner, and answer what the chat app
    answered.

    The chats are one of the workspace's apps', the chat app, and the message is passed to its own send route,
    which delivers it to whichever agent is taking the chat's messages, and delivers one ``message_id`` once
    however often it is sent. The answer is the chat app's, under the chat app's status and with every field of
    its body: 200 with a ``status`` for a message delivered, 202 for one it holds for an agent the chat is waiting
    on, and its refusal, a ``detail`` and whatever else it says, under 400, 404 (no such chat), 409, 500 or 503.

    Anyone but the owner is refused with 403 OWNER_ONLY: the route is for what the owner's client tells an agent
    on the owner's behalf. When no app of the workspace takes such a message yet, or the chat app is not running,
    does not answer in time or answers anything else, the answer is 503 CHAT_UNAVAILABLE, which carries a ``code``
    where the chat app's own 503 carries none. Sending the same ``message_id`` again later is right for both.
    """
    _admit(is_changing_the_workspace=True)
    _require_owner(_CHAT_MESSAGE_OWNER_ONLY_REFUSAL_DETAIL)
    body = _body(ChatMessageRequest)
    try:
        answer = pass_message_to_chat(
            get_state().shell.inventory.entries(),
            chat_id,
            body.message,
            body.message_id,
            request.headers.get(IDENTITY_HEADER),
        )
    except ChatAppUnavailableError as e:
        raise _chat_unavailable(str(e)) from e
    if answer.status in _CHAT_MESSAGE_TAKEN_STATUSES:
        answer_model: type[BaseModel] = ChatMessageAnswer
    elif answer.status in _CHAT_MESSAGE_REFUSED_STATUSES:
        answer_model = ChatMessageRefusal
    else:
        logger.warning("The chat app answered a message for {} under {}", chat_id, answer.status)
        raise _chat_unavailable(NOT_AN_ANSWER_DETAIL)
    try:
        return model_response(answer_model.model_validate(answer.body), answer.status)
    except ValidationError as e:
        logger.warning("The chat app answered a message for {} under {} unreadably: {}", chat_id, answer.status, e)
        raise _chat_unavailable(NOT_AN_ANSWER_DETAIL) from e


# The notifications


def _notifications_refusal(detail: str, code: str, status: int) -> Response:
    """A refusal of the notifications route as the error object every workspace route answers, built here since
    the route is schemaless and so cannot answer through ``model_response``."""
    response = jsonify(WorkspaceRouteError(detail=detail, code=code).model_dump(mode="json"))
    response.status_code = status
    return response


def relay_notifications(version: str, operation: str) -> ResponseReturnValue:
    """Carry a call to the workspace's inbox, and answer what the inbox answered.

    The workspace's notifications are kept by its app named ``inbox``, which serves its contract under
    ``/api/notifications/<version>/<operation>``. The call is carried there as it came, with its method, its query
    string, its body and the identity it arrived under, and the inbox's answer comes back under its own status:
    the inbox decides who may call it, and which versions and operations it serves.

    Three answers are the shell's own. When no app of the workspace is named ``inbox``, or the inbox answers 404
    with any body, which is a version or operation it does not serve or a route a change to it broke, the answer
    is 409 NO_INBOX: the workspace has no inbox a client of that version can use. When the inbox does not take the
    connection in 5 seconds, does not answer in 10, or answers anything else that is no JSON object, the answer is
    503 INBOX_UNAVAILABLE, and asking again later is right. A preview shell carries nothing to the live inbox, and answers 403 PREVIEW.
    """
    request_identity()
    # A read reaches the live inbox as a write does, so a preview carries neither.
    if get_state().is_preview:
        return _notifications_refusal(_PREVIEW_REFUSAL_DETAIL, CODE_PREVIEW, HTTP_FORBIDDEN)
    try:
        answer = pass_to_inbox(
            get_state().shell.inventory.entries(),
            request.method,
            version,
            operation,
            request.query_string,
            request.get_data(),
            request.headers.get(IDENTITY_HEADER),
        )
    except (InboxNotRegisteredError, InboxServesNoSuchCallError) as e:
        return _notifications_refusal(str(e), CODE_NO_INBOX, HTTP_CONFLICT)
    except InboxUnavailableError as e:
        return _notifications_refusal(str(e), CODE_INBOX_UNAVAILABLE, HTTP_SERVICE_UNAVAILABLE)
    response = jsonify(answer.body)
    response.status_code = answer.status
    return response


# The apps and the wallpaper


def read_apps() -> ResponseReturnValue:
    """The workspace's apps: every registered app that is not internal, in the registry's order, each with its
    name, its origin label, the name a person reads for it, whether it is part of the workspace itself, and the
    SVG markup of its icon.

    They are the apps the sharing read lists as shareable. Those that are not part of the workspace itself are
    the apps built on it, which a client lists as the workspace's own. An icon is the app's own markup: a client
    draws it as an image, so nothing in it runs.
    """
    _admit(is_changing_the_workspace=False)
    return model_response(
        WorkspaceAppsResponse(
            apps=tuple(
                WorkspaceApp(**_shareable_app(row).model_dump(), icon=row.icon or "") for row in _shareable_rows()
            )
        )
    )


def read_wallpaper() -> ResponseReturnValue:
    """The image of the workspace's wallpaper, which is the one its first desktop wears, under the image's own
    content type; 204 with no body when that desktop wears its theme's default, the workspace has no desktop
    yet, or the image is gone.

    The image carries an ``ETag`` and ``Cache-Control: private, no-cache``, so a browser that holds it asks again
    and is answered 304 while it has not changed. A page of another origin reads it with a credentialed request
    of its own code, as it reads every workspace route; an image element of another site is refused.
    """
    _admit(is_changing_the_workspace=False)
    shell = get_state().shell
    desktops = shell.desktops.list_desktops()
    wallpaper = desktops[0].wallpaper if desktops else None
    path = resolve_wallpaper_file(wallpaper, wallpaper_directories()) if wallpaper is not None else None
    if path is None:
        return "", HTTP_NO_CONTENT
    response = send_file(path, conditional=True, etag=True)
    response.headers["Cache-Control"] = _WALLPAPER_CACHE_CONTROL
    return response


def _route(
    request_model: type[BaseModel] | None,
    response_model: type[BaseModel] | None,
    success_status: int = HTTP_OK,
    other_answers: tuple[AlternateResponse, ...] = (),
) -> RouteModels:
    """A workspace route's models: what it takes, what it answers, and the error object under each failure status."""
    return RouteModels(
        request_model=request_model,
        response_model=response_model,
        success_status=success_status,
        alternate_responses=(
            *other_answers,
            *(AlternateResponse(status=status, model=WorkspaceRouteError) for status in _ERROR_STATUSES),
        ),
    )


# What the suggestion routes answer when the app that holds the switches cannot be asked, or holds none.
_SUGGESTIONS_FAILURES: Final[tuple[AlternateResponse, ...]] = (
    AlternateResponse(status=HTTP_NOT_IMPLEMENTED, model=WorkspaceRouteError),
    AlternateResponse(status=HTTP_SERVICE_UNAVAILABLE, model=WorkspaceRouteError),
)

# The inbox's contract is the inbox app's, which versions it in the path; the shell passes its JSON on as it is.
_NOTIFICATIONS_SCHEMALESS_REASON: Final[str] = (
    "The inbox app's own JSON answer, passed on under the app's status; the inbox's versioned contract describes it"
)

WORKSPACE_ROUTE_TABLE: RouteTable = {
    ("GET", STATUS_ROUTE): _route(None, WorkspaceStatusResponse),
    ("GET", SHARING_ROUTE): _route(None, SharingStateResponse),
    ("PUT", SHARING_GRANTS_ROUTE): _route(
        ReplaceGrantsRequest,
        GrantsStoredResponse,
        other_answers=(
            AlternateResponse(status=HTTP_BAD_REQUEST, model=InvalidGrantsError),
            AlternateResponse(status=HTTP_CONFLICT, model=MovedGrantsError),
        ),
    ),
    ("PUT", PROFILE_ROUTE): _route(ProfileSnapshotRequest, ProfileWrittenResponse),
    ("PUT", TIMEZONE_ROUTE): _route(TimezoneRequest, TimezoneResponse),
    ("GET", BACKUPS_ROUTE): _route(None, BackupState),
    ("PUT", BACKUP_DESTINATION_ROUTE): _route(
        BackupDestinationRequest,
        BackupState,
        success_status=HTTP_ACCEPTED,
        other_answers=(
            AlternateResponse(status=HTTP_OK, model=BackupState),
            AlternateResponse(status=HTTP_CONFLICT, model=BackupOperationRunningRefusal),
        ),
    ),
    ("GET", BACKUP_CREDENTIALS_ROUTE): _route(None, BackupCredentials),
    ("PUT", BACKUP_VERIFICATION_ROUTE): _route(BackupVerificationModel, BackupVerificationModel),
    ("POST", BACKUP_RUNS_ROUTE): _route(None, BackupState, success_status=HTTP_ACCEPTED),
    ("PUT", BACKUP_SETTINGS_ROUTE): _route(BackupSettingsRequest, BackupState),
    ("GET", BACKUP_SNAPSHOTS_ROUTE): _route(None, BackupSnapshotsResponse),
    ("POST", BACKUP_EXPORT_ROUTE): _route(
        BackupExportRequest,
        BackupExportReserved,
        success_status=HTTP_CREATED,
        other_answers=(AlternateResponse(status=HTTP_CONFLICT, model=BackupOperationRunningRefusal),),
    ),
    # The zip itself is no JSON, so the answer names no model; the route is modelled for its refusals.
    ("GET", BACKUP_EXPORT_ROUTE): _route(
        None, None, other_answers=(AlternateResponse(status=HTTP_NOT_FOUND, model=WorkspaceRouteError),)
    ),
    ("GET", UPDATE_ROUTE): _route(None, UpdateStateResponse),
    ("POST", UPDATE_START_ROUTE): _route(
        UpdateStartRequest,
        UpdateOutcomeResponse,
        other_answers=(AlternateResponse(status=HTTP_ACCEPTED, model=UpdateOutcomeResponse),),
    ),
    ("PUT", UPDATE_SCHEDULE_ROUTE): _route(UpdateScheduleRequest, UpdateOutcomeResponse),
    ("PATCH", UPDATE_SCHEDULE_ROUTE): _route(UpdateScheduleRefreshRequest, UpdateScheduleRefreshedResponse),
    ("DELETE", UPDATE_SCHEDULE_ROUTE): _route(None, UpdateScheduleCancelledResponse),
    ("POST", UPDATE_SKIP_ROUTE): _route(UpdateSkipRequest, UpdateSkippedResponse),
    ("POST", UPDATE_DISMISSALS_ROUTE): _route(UpdateDismissalsRequest, UpdateDismissedResponse),
    ("PUT", UPDATE_SETTINGS_ROUTE): _route(UpdateSettingsModel, UpdateSettingsWrittenResponse),
    ("GET", SUGGESTIONS_ROUTE): _route(None, SuggestionSettingsResponse, other_answers=_SUGGESTIONS_FAILURES),
    ("PUT", SUGGESTIONS_ROUTE): _route(
        SuggestionSettingsRequest, SuggestionSettingsResponse, other_answers=_SUGGESTIONS_FAILURES
    ),
    # The same two failures as the suggestion routes: the app that holds the setting cannot be asked, or holds none.
    ("GET", CLOUD_CONNECTIONS_ROUTE): _route(None, CloudConnectionsResponse, other_answers=_SUGGESTIONS_FAILURES),
    ("PUT", CLOUD_CONNECTIONS_ROUTE): _route(
        CloudConnectionsRequest, CloudConnectionsResponse, other_answers=_SUGGESTIONS_FAILURES
    ),
    ("GET", APPS_ROUTE): _route(None, WorkspaceAppsResponse),
    ("GET", WALLPAPER_ROUTE): SchemalessRoute(
        reason="The image of the first desktop's wallpaper, under its own content type; 204 with no body when "
        "that desktop wears its theme's default"
    ),
    ("POST", CHAT_MESSAGE_ROUTE): _route(
        ChatMessageRequest,
        ChatMessageAnswer,
        other_answers=(
            AlternateResponse(status=HTTP_ACCEPTED, model=ChatMessageAnswer),
            *(AlternateResponse(status=status, model=ChatMessageRefusal) for status in _CHAT_MESSAGE_REFUSED_STATUSES),
            AlternateResponse(status=HTTP_SERVICE_UNAVAILABLE, model=WorkspaceRouteError),
        ),
    ),
    ("GET", NOTIFICATIONS_ROUTE): SchemalessRoute(reason=_NOTIFICATIONS_SCHEMALESS_REASON),
    ("POST", NOTIFICATIONS_ROUTE): SchemalessRoute(reason=_NOTIFICATIONS_SCHEMALESS_REASON),
}

# The operation each route serves, as the status route names it; the status route itself serves none.
WORKSPACE_OPERATION_BY_ROUTE: Final[dict[tuple[str, str], str]] = {
    ("GET", SHARING_ROUTE): OPERATION_SHARING_READ,
    ("PUT", SHARING_GRANTS_ROUTE): OPERATION_SHARING_GRANTS_WRITE,
    ("PUT", PROFILE_ROUTE): OPERATION_PROFILE_WRITE,
    ("PUT", TIMEZONE_ROUTE): OPERATION_TIMEZONE_WRITE,
    ("GET", BACKUPS_ROUTE): OPERATION_BACKUPS_READ,
    ("PUT", BACKUP_DESTINATION_ROUTE): OPERATION_BACKUPS_DESTINATION_WRITE,
    ("GET", BACKUP_CREDENTIALS_ROUTE): OPERATION_BACKUPS_CREDENTIALS_READ,
    ("PUT", BACKUP_VERIFICATION_ROUTE): OPERATION_BACKUPS_VERIFICATION_WRITE,
    ("POST", BACKUP_RUNS_ROUTE): OPERATION_BACKUPS_RUN_START,
    ("PUT", BACKUP_SETTINGS_ROUTE): OPERATION_BACKUPS_SETTINGS_WRITE,
    ("GET", BACKUP_SNAPSHOTS_ROUTE): OPERATION_BACKUPS_SNAPSHOTS_READ,
    ("POST", BACKUP_EXPORT_ROUTE): OPERATION_BACKUPS_EXPORT_START,
    ("GET", BACKUP_EXPORT_ROUTE): OPERATION_BACKUPS_EXPORT_READ,
    ("GET", UPDATE_ROUTE): OPERATION_UPDATE_READ,
    ("POST", UPDATE_START_ROUTE): OPERATION_UPDATE_START,
    ("PUT", UPDATE_SCHEDULE_ROUTE): OPERATION_UPDATE_SCHEDULE_WRITE,
    ("PATCH", UPDATE_SCHEDULE_ROUTE): OPERATION_UPDATE_SCHEDULE_REFRESH,
    ("DELETE", UPDATE_SCHEDULE_ROUTE): OPERATION_UPDATE_SCHEDULE_CANCEL,
    ("POST", UPDATE_SKIP_ROUTE): OPERATION_UPDATE_SKIP,
    ("POST", UPDATE_DISMISSALS_ROUTE): OPERATION_UPDATE_DISMISS,
    ("PUT", UPDATE_SETTINGS_ROUTE): OPERATION_UPDATE_SETTINGS_WRITE,
    ("GET", SUGGESTIONS_ROUTE): OPERATION_SUGGESTIONS_READ,
    ("PUT", SUGGESTIONS_ROUTE): OPERATION_SUGGESTIONS_WRITE,
    ("GET", CLOUD_CONNECTIONS_ROUTE): OPERATION_CLOUD_CONNECTIONS_READ,
    ("PUT", CLOUD_CONNECTIONS_ROUTE): OPERATION_CLOUD_CONNECTIONS_WRITE,
    ("GET", APPS_ROUTE): OPERATION_APPS_READ,
    ("GET", WALLPAPER_ROUTE): OPERATION_WALLPAPER_READ,
    ("POST", CHAT_MESSAGE_ROUTE): OPERATION_CHATS_MESSAGE_SEND,
    ("GET", NOTIFICATIONS_ROUTE): OPERATION_NOTIFICATIONS_READ,
    ("POST", NOTIFICATIONS_ROUTE): OPERATION_NOTIFICATIONS_WRITE,
}

# A view takes the variable parts of its route's path.
_VIEW_BY_ROUTE: Final[dict[tuple[str, str], Callable[..., ResponseReturnValue]]] = {
    ("GET", STATUS_ROUTE): workspace_status,
    ("GET", SHARING_ROUTE): read_sharing,
    ("PUT", SHARING_GRANTS_ROUTE): replace_sharing_grants,
    ("PUT", PROFILE_ROUTE): write_profile,
    ("PUT", TIMEZONE_ROUTE): write_timezone,
    ("GET", BACKUPS_ROUTE): read_backups,
    ("PUT", BACKUP_DESTINATION_ROUTE): write_backup_destination,
    ("GET", BACKUP_CREDENTIALS_ROUTE): read_backup_credentials_of_workspace,
    ("PUT", BACKUP_VERIFICATION_ROUTE): write_backup_verification,
    ("POST", BACKUP_RUNS_ROUTE): start_backup_run,
    ("PUT", BACKUP_SETTINGS_ROUTE): write_backup_settings,
    ("GET", BACKUP_SNAPSHOTS_ROUTE): read_backup_snapshots,
    ("POST", BACKUP_EXPORT_ROUTE): start_backup_export,
    ("GET", BACKUP_EXPORT_ROUTE): read_backup_export,
    ("GET", UPDATE_ROUTE): read_update,
    ("POST", UPDATE_START_ROUTE): start_update_now,
    ("PUT", UPDATE_SCHEDULE_ROUTE): arm_update_schedule,
    ("PATCH", UPDATE_SCHEDULE_ROUTE): refresh_update_schedule,
    ("DELETE", UPDATE_SCHEDULE_ROUTE): cancel_update_schedule,
    ("POST", UPDATE_SKIP_ROUTE): skip_update,
    ("POST", UPDATE_DISMISSALS_ROUTE): dismiss_update,
    ("PUT", UPDATE_SETTINGS_ROUTE): write_update_settings_of_workspace,
    ("GET", SUGGESTIONS_ROUTE): read_suggestions,
    ("PUT", SUGGESTIONS_ROUTE): write_suggestions,
    ("GET", CLOUD_CONNECTIONS_ROUTE): read_cloud_connections_setting,
    ("PUT", CLOUD_CONNECTIONS_ROUTE): write_cloud_connections_setting,
    ("GET", APPS_ROUTE): read_apps,
    ("GET", WALLPAPER_ROUTE): read_wallpaper,
    ("POST", CHAT_MESSAGE_ROUTE): send_chat_message,
    ("GET", NOTIFICATIONS_ROUTE): relay_notifications,
    ("POST", NOTIFICATIONS_ROUTE): relay_notifications,
}


@pure
def workspace_route_rule(path: str) -> str:
    """A workspace route's path as the Flask rule it is registered under: a ``{name}`` of the route table's
    spelling as ``<name>``."""
    return path.replace("{", "<").replace("}", ">")


# The Flask rule of every workspace route: what the request guard admits the hosted web client's page to.
WORKSPACE_ROUTE_RULES: Final[frozenset[str]] = frozenset(
    workspace_route_rule(path) for _method, path in WORKSPACE_ROUTE_TABLE
)


def register_workspace_routes(application: Flask) -> None:
    """Register every workspace route on ``application``."""
    application.register_error_handler(WorkspaceRouteRefusal, _answer_refusal)
    for (method, path), view in _VIEW_BY_ROUTE.items():
        route_name = path.removeprefix(WORKSPACE_ROUTE_PREFIX).replace("/", "_").replace("{", "").replace("}", "")
        application.add_url_rule(
            workspace_route_rule(path),
            view_func=view,
            methods=[method],
            endpoint=f"workspace_{method.lower()}{route_name}",
        )
