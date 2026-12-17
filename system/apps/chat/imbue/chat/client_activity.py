"""What the chat app reports for the shell's client-activity log (desktop contracts.md section 5.1).

A send: which client (and desktop) a message to a chat came from, and whether its sender is the workspace's owner,
so agents can attribute requests through ``workspace-layout context``. Every path a person's message enters a chat through reports it the same way, whatever
the chat's kind: the send path (which a room's message takes as an agent chat's does) and the switch route. The log
is the shell's and is keyed by chat id, so the report names the chat alone; a caller naming no client or no desktop
(a script, a legacy page) is not recorded, and neither is anything a secondary chat (a preview) hears.

The AI provider accounts: a sign-in committed, an account removed, and the first run's provider page shown and left.
Those reports carry the kind of provider (its lane), how many accounts are connected, and for a sign-in or a removal
the account's number among its lane's and the kind of credential it holds, never an account's id, its name, or the
credential itself.

A suggestion of the workspace's first conversation picked: its id, one of a fixed set, never its words.
"""

import threading

from loguru import logger
from workspace_layout.errors import InvalidLayoutValueError
from workspace_layout.interfaces import ShellLayoutInterface
from workspace_layout.ops import ClientActivityReport
from workspace_layout.ops import FirstChatSuggestionReport
from workspace_layout.ops import ProviderActivityReport
from workspace_layout.primitives import ClientActivityKind
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import FirstChatSuggestionId
from workspace_layout.primitives import ProviderActivityKind
from workspace_layout.primitives import ProviderCredentialKind
from workspace_layout.primitives import ProviderLane

from imbue.chat.accounts import AccountError
from imbue.chat.accounts import read_index
from imbue.chat.models import SendMessageRequest
from imbue.chat.primitives import CHAT_APP_NAME
from imbue.chat.primitives import ChatId
from imbue.imbue_common.pure import pure


@pure
def is_client_activity_reportable(send_message_request: SendMessageRequest) -> bool:
    """Whether a send names the client and the desktop the shell's activity log keys on (a legacy or unframed caller names neither)."""
    return send_message_request.client_id != "" and send_message_request.desktop_id != ""


@pure
def client_activity_report(
    chat_id: ChatId, send_message_request: SendMessageRequest, is_owner: bool | None
) -> ClientActivityReport:
    """The shell's client-activity report for one send (desktop contracts.md section 5.1), keyed by chat, with
    whether its sender is the workspace's owner (None when no person's page sent it). Raises
    InvalidLayoutValueError when the send's client or desktop is not an id the shell would take."""
    return ClientActivityReport(
        client_id=ClientId(send_message_request.client_id),
        desktop_id=DesktopId(send_message_request.desktop_id),
        kind=ClientActivityKind.MESSAGE,
        app=str(CHAT_APP_NAME),
        key=chat_id,
        text=send_message_request.message,
        is_owner=is_owner,
    )


def record_client_message_activity(
    shell: ShellLayoutInterface,
    chat_id: ChatId,
    send_message_request: SendMessageRequest,
    is_secondary: bool,
    is_owner: bool | None,
) -> None:
    """Tell the shell which client (and desktop) a message came from, so agents can attribute requests through
    ``workspace-layout context``. Callers naming no client or no desktop are not recorded, and neither is anything a
    secondary chat (a preview) hears: the shell's activity log is the live chat's. Reported on its own thread:
    the shell is a separate app, and a send must not wait on it."""
    if is_secondary or not is_client_activity_reportable(send_message_request):
        return
    try:
        report = client_activity_report(chat_id, send_message_request, is_owner)
    except InvalidLayoutValueError as e:
        logger.warning("Skipped reporting a send of chat {} to the shell: {}", chat_id, e)
        return
    threading.Thread(
        target=shell.record_client_activity, args=(report,), name="client-activity-report", daemon=True
    ).start()


@pure
def provider_lane(lane: str) -> ProviderLane | None:
    """The lane as the shell's reports spell it, or None for one the shell's log has no word for."""
    try:
        return ProviderLane(lane)
    except ValueError:
        return None


@pure
def reported_client_id(client_id: str) -> ClientId | None:
    """The client a page named for a report, or None when it named none or one the shell would refuse."""
    try:
        return ClientId(client_id)
    except InvalidLayoutValueError:
        return None


def _connected_account_count() -> int | None:
    """How many accounts are connected right now, or None, logged, when the index cannot be read: the report is
    skipped then, and what it reports on carries on."""
    try:
        return len(read_index().accounts)
    except AccountError as e:
        logger.warning("Skipped a provider report to the shell: {}", e)
        return None


def _report_provider_activity(shell: ShellLayoutInterface, report: ProviderActivityReport) -> None:
    """Reported on its own thread: the shell is a separate app, and nothing here waits on it."""
    threading.Thread(
        target=shell.record_provider_activity, args=(report,), name="provider-activity-report", daemon=True
    ).start()


def report_provider_connected(
    shell: ShellLayoutInterface,
    lane: str,
    is_new_account: bool,
    account_seq: int,
    credential_kind: ProviderCredentialKind,
) -> None:
    """Tell the shell a provider sign-in was committed on ``lane``, with how many accounts are connected now, the
    account's number among the lane's (its seq) and the kind of credential it stored. A lane the shell's log has no
    word for is not reported."""
    reported_lane = provider_lane(lane)
    if reported_lane is None:
        logger.warning("Skipped reporting a sign-in on lane {!r}: the shell's log does not list it", lane)
        return
    account_count = _connected_account_count()
    if account_count is None:
        return
    _report_provider_activity(
        shell,
        ProviderActivityReport(
            kind=ProviderActivityKind.PROVIDER_CONNECTED,
            lane=reported_lane,
            is_new_account=is_new_account,
            account_count=account_count,
            account_seq=account_seq,
            credential_kind=credential_kind,
        ),
    )


def report_provider_disconnected(
    shell: ShellLayoutInterface, lane: str, account_seq: int, credential_kind: ProviderCredentialKind
) -> None:
    """Tell the shell an account on ``lane`` was removed, with how many accounts are left, its number among the
    lane's (its seq) and the kind of credential it held. A lane the shell's log has no word for is not reported."""
    reported_lane = provider_lane(lane)
    if reported_lane is None:
        logger.warning("Skipped reporting a removed account on lane {!r}: the shell's log does not list it", lane)
        return
    account_count = _connected_account_count()
    if account_count is None:
        return
    _report_provider_activity(
        shell,
        ProviderActivityReport(
            kind=ProviderActivityKind.PROVIDER_DISCONNECTED,
            lane=reported_lane,
            account_count=account_count,
            account_seq=account_seq,
            credential_kind=credential_kind,
        ),
    )


def report_provider_step(shell: ShellLayoutInterface, is_done: bool, client_id: str) -> None:
    """Tell the shell the first run's provider page was shown, or (``is_done``) left, on the client the page named,
    with how many accounts are connected at that moment."""
    account_count = _connected_account_count()
    if account_count is None:
        return
    _report_provider_activity(
        shell,
        ProviderActivityReport(
            kind=ProviderActivityKind.PROVIDER_STEP_DONE if is_done else ProviderActivityKind.PROVIDER_STEP_SHOWN,
            client_id=reported_client_id(client_id),
            account_count=account_count,
        ),
    )


def report_first_chat_suggestion(
    shell: ShellLayoutInterface, suggestion_id: FirstChatSuggestionId, client_id: str, is_owner: bool
) -> None:
    """Tell the shell a suggestion of the workspace's first conversation was picked, by its id (never its words),
    with the client the pick came from (none when the send named none) and whether its sender is the owner.
    Reported on its own thread: the shell is a separate app, and a send must not wait on it."""
    report = FirstChatSuggestionReport(
        suggestion_id=suggestion_id, client_id=reported_client_id(client_id), is_owner=is_owner
    )
    threading.Thread(
        target=shell.record_first_chat_suggestion, args=(report,), name="first-chat-suggestion-report", daemon=True
    ).start()
