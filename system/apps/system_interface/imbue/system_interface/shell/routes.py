"""The shell's HTTP routes beside the desktop routes (desktop contracts.md sections 5 and 8): the client-activity
report, an app's stop and start, the clients and the inventory, and the agent-facing op route."""

import json
import time
from typing import Final
from typing import assert_never

from app_manifest.manifest import PinStyle
from app_manifest.primitives import AppName
from disk_headroom.full import is_disk_full_error
from flask import Flask
from flask import request
from flask.typing import ResponseReturnValue
from loguru import logger
from onboarding_activity.markers import Marker
from workspace_layout.answers import ClientsListing
from workspace_layout.client import SHELL_REQUEST_SLOW_SECONDS
from workspace_layout.errors import InvalidLayoutValueError
from workspace_layout.feed import BubblePost
from workspace_layout.feed import ChatsActivityReport
from workspace_layout.ops import ClientActivityReport
from workspace_layout.ops import FirstChatSuggestionReport
from workspace_layout.ops import OpRequester
from workspace_layout.ops import ProviderActivityReport
from workspace_layout.ops import parse_op_body
from workspace_layout.primitives import ClientActivityKind
from workspace_layout.primitives import ClientId
from workspace_layout.records import EntryPresentation
from workspace_layout.records import Viewport
from workspace_layout.shell_url import BUBBLES_ROUTE
from workspace_layout.shell_url import CHATS_ACTIVITY_ROUTE
from workspace_layout.shell_url import CLIENTS_ROUTE
from workspace_layout.shell_url import CLIENT_ACTIVITY_ROUTE
from workspace_layout.shell_url import FIRST_CHAT_ACTIVITY_ROUTE
from workspace_layout.shell_url import INVENTORY_ROUTE
from workspace_layout.shell_url import LAYOUT_OP_ROUTE
from workspace_layout.shell_url import POPPED_OUT_REFUSAL_STATUS
from workspace_layout.shell_url import PROVIDER_ACTIVITY_ROUTE

from imbue.app_sdk.errors import InvalidIdentityValueError
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.system_interface.app_context import get_state
from imbue.system_interface.presence import utc_now
from imbue.system_interface.request_helpers import answer_disk_full
from imbue.system_interface.shell.api_models import AppRunningState
from imbue.system_interface.shell.api_models import EmbedderMessageRelayResponse
from imbue.system_interface.shell.api_models import LaunchRefusalResponse
from imbue.system_interface.shell.api_models import PendingUpdateResponse
from imbue.system_interface.shell.api_models import UpdateRollbackStarted
from imbue.system_interface.shell.clients import client_view
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.data_types import ClientShownRequest
from imbue.system_interface.shell.data_types import ONBOARDING_ACTIVITY_ROUTE
from imbue.system_interface.shell.data_types import OnboardingActivityReport
from imbue.system_interface.shell.data_types import stoppable_program_of
from imbue.system_interface.shell.desktop_routes import dispatch_desktop_op
from imbue.system_interface.shell.desktop_routes import inventory_clients
from imbue.system_interface.shell.desktop_routes import inventory_document
from imbue.system_interface.shell.desktop_routes import register_desktop_routes
from imbue.system_interface.shell.desktop_routes import show_page_for_client
from imbue.system_interface.shell.embedder_messages import EmbedderMessageRelayRequest
from imbue.system_interface.shell.embedder_messages import MessageDelivery
from imbue.system_interface.shell.embedder_messages import ShownPage
from imbue.system_interface.shell.embedder_messages import deliver_forwarded_message
from imbue.system_interface.shell.embedder_messages import forwarded_messages
from imbue.system_interface.shell.embedder_messages import message_delivery_view
from imbue.system_interface.shell.embedder_messages import shown_pages
from imbue.system_interface.shell.errors import APP_UNAVAILABLE_SENTENCE
from imbue.system_interface.shell.errors import AppLifecycleRefusedError
from imbue.system_interface.shell.errors import ClientNotFoundError
from imbue.system_interface.shell.errors import DesktopConflictError
from imbue.system_interface.shell.errors import DesktopNotFoundError
from imbue.system_interface.shell.errors import DesktopValueError
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.errors import LastDesktopError
from imbue.system_interface.shell.errors import LaunchFailureError
from imbue.system_interface.shell.errors import LaunchRefusedError
from imbue.system_interface.shell.errors import LaunchUnavailableError
from imbue.system_interface.shell.errors import LayoutOpError
from imbue.system_interface.shell.errors import NoMessageHandlerError
from imbue.system_interface.shell.errors import NoTargetClientError
from imbue.system_interface.shell.errors import PinnedWindowError
from imbue.system_interface.shell.errors import RefusalKind
from imbue.system_interface.shell.errors import ShellError
from imbue.system_interface.shell.errors import StalePlacementsSaveError
from imbue.system_interface.shell.errors import SupervisorProgramActionError
from imbue.system_interface.shell.errors import UnknownAppError
from imbue.system_interface.shell.errors import UpdateNoticeCommandError
from imbue.system_interface.shell.errors import UpdateNoticeRefusedError
from imbue.system_interface.shell.errors import WallpaperNotFoundError
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.errors import WindowPoppedOutError
from imbue.system_interface.shell.onboarding_markers import set_onboarding_marker
from imbue.system_interface.shell.port_parking import ParkedPageKind
from imbue.system_interface.shell.primitives import AppLifecycleAction
from imbue.system_interface.shell.resource_gauge import RESOURCE_GAUGE_ROUTE
from imbue.system_interface.shell.resource_gauge import RESOURCE_GAUGE_SETTINGS_ROUTE
from imbue.system_interface.shell.resource_gauge import ResourceGaugeSettings
from imbue.system_interface.shell.route_helpers import HTTP_ACCEPTED
from imbue.system_interface.shell.route_helpers import HTTP_BAD_GATEWAY
from imbue.system_interface.shell.route_helpers import HTTP_BAD_REQUEST
from imbue.system_interface.shell.route_helpers import HTTP_CONFLICT
from imbue.system_interface.shell.route_helpers import HTTP_FORBIDDEN
from imbue.system_interface.shell.route_helpers import HTTP_INTERNAL_ERROR
from imbue.system_interface.shell.route_helpers import HTTP_NOT_FOUND
from imbue.system_interface.shell.route_helpers import HTTP_NO_CONTENT
from imbue.system_interface.shell.route_helpers import HTTP_OK
from imbue.system_interface.shell.route_helpers import HTTP_PRECONDITION_FAILED
from imbue.system_interface.shell.route_helpers import detail_response
from imbue.system_interface.shell.route_helpers import request_identity
from imbue.system_interface.shell.route_helpers import require_loopback
from imbue.system_interface.shell.state import ShellState
from imbue.system_interface.shell.theme_routes import register_theme_routes
from imbue.system_interface.shell.tour import TOUR_ROUTE
from imbue.system_interface.shell.tour import TourProgress
from imbue.system_interface.shell.tray_feed import speakers_client_ids


def _answer_shell_error(error: ShellError) -> ResponseReturnValue:
    if is_disk_full_error(error):
        # The shell's frontend words a full disk by its kind (and offers to free up space), so a refusal that names one
        # keeps it beside the disk-full line every other caller reads.
        return answer_disk_full(error, error.user_facing_message, None if error.kind is None else error.kind.value)
    match error:
        case (
            UnknownAppError()
            | NoMessageHandlerError()
            | ClientNotFoundError()
            | DesktopNotFoundError()
            | WindowNotFoundError()
            | WallpaperNotFoundError()
        ):
            status = HTTP_NOT_FOUND
        case (
            DesktopConflictError()
            | LastDesktopError()
            | StalePlacementsSaveError()
            | PinnedWindowError()
            | UpdateNoticeRefusedError()
        ):
            status = HTTP_CONFLICT
        case UpdateNoticeCommandError():
            logger.opt(exception=error).error("An update-notice verb failed")
            status = HTTP_INTERNAL_ERROR
        case (
            InvalidShellValueError()
            | AppLifecycleRefusedError()
            | LayoutOpError()
            | DesktopValueError()
            | LaunchRefusedError()
        ):
            status = HTTP_BAD_REQUEST
        case LaunchUnavailableError():
            status = HTTP_BAD_GATEWAY
        case NoTargetClientError():
            status = HTTP_PRECONDITION_FAILED
        case WindowPoppedOutError():
            status = POPPED_OUT_REFUSAL_STATUS
        case _:
            logger.opt(exception=error).error("Failed to serve a shell request")
            status = HTTP_INTERNAL_ERROR
    if isinstance(error, LaunchFailureError) and error.retry_advice is not None:
        return model_response(
            LaunchRefusalResponse(
                detail=str(error),
                user_facing_message=error.user_facing_message,
                routine=error.is_routine,
                kind=None if error.kind is None else error.kind.value,
                retry_advice=error.retry_advice,
            ),
            status,
        )
    return detail_response(str(error), status, error.user_facing_message, is_routine=error.is_routine, kind=error.kind)


def _answer_layout_value_error(error: InvalidLayoutValueError | InvalidIdentityValueError) -> ResponseReturnValue:
    """A value off the layout wire's rule (an id, a requester) in a request: the caller's to fix."""
    return detail_response(str(error), HTTP_BAD_REQUEST)


def _shell() -> ShellState:
    return get_state().shell


# What a preview shell answers to a verb whose effect lands outside its own copy of the state: an
# app's stop and start reach supervisord, the update notice's verbs act on the live apply's
# rollback point, and the embedder-message relay posts to live apps. Everything else a preview
# offers (opening, placing, and closing windows, a refresh, the interface reload, the avatar)
# edits the preview's own state or reaches only the preview's own windows, so it stays live for
# the person judging the change.
PREVIEW_REFUSAL_DETAIL: Final[str] = "This is a preview of a proposed change; it cannot change the live workspace."


def _refuse_if_preview() -> ResponseReturnValue | None:
    if get_state().is_preview:
        return detail_response(
            PREVIEW_REFUSAL_DETAIL, HTTP_FORBIDDEN, user_facing_message=PREVIEW_REFUSAL_DETAIL, is_routine=True
        )
    return None


def _entry_or_raise(name: str) -> AppInventoryEntry:
    entry = _shell().inventory.entry(name)
    if entry is None:
        raise UnknownAppError(
            f"No registered app named {name!r}",
            user_facing_message=APP_UNAVAILABLE_SENTENCE,
            kind=RefusalKind.APP_UNAVAILABLE,
        )
    return entry


# Section 5.1: the client-activity report


def client_activity_route() -> ResponseReturnValue:
    """Record what a client did (a message sent from a chat page), for the shell's activity log; loopback only."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    report = parse_request_body(ClientActivityReport)
    shell = _shell()
    match report.kind:
        case ClientActivityKind.MESSAGE:
            shell.activity.append_message(report)
        case _ as unreachable:
            assert_never(unreachable)
    return "", HTTP_NO_CONTENT


def provider_activity_route() -> ResponseReturnValue:
    """Record what the chat app reports of the workspace's AI provider accounts (one connected or removed, the first
    run's provider page shown or left), for the shell's activity log; loopback only."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    _shell().record_provider_activity(parse_request_body(ProviderActivityReport))
    return "", HTTP_NO_CONTENT


def first_chat_activity_route() -> ResponseReturnValue:
    """Record what the chat app reports of a suggestion picked in the workspace's first conversation, for the
    shell's activity log; loopback only."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    _shell().record_first_chat_suggestion(parse_request_body(FirstChatSuggestionReport))
    return "", HTTP_NO_CONTENT


def onboarding_activity_route() -> ResponseReturnValue:
    """Record what the owner's shell page reports of the onboarding surfaces (the tour's cards, a click on the
    onboarding checklist, a tile of Getting Started), for the shell's activity log. The log's onboarding events are
    the owner's, so a visitor's report is refused."""
    if not request_identity().owner:
        return detail_response("only the workspace's owner reports onboarding activity", HTTP_FORBIDDEN)
    _shell().record_onboarding_activity(parse_request_body(OnboardingActivityReport).root)
    return "", HTTP_NO_CONTENT


# The tray's feed (the multiplayer spec, sections 6.4 and 6.5)


def bubbles_route() -> ResponseReturnValue:
    """A message somebody just said, or a chat's notification to the user, for the speaker's tray entry and its
    speech bubble: broadcast to every window but the speaker's own clients; loopback only."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    bubble = parse_request_body(BubblePost)
    shell = _shell()
    owner_key = get_state().roster.owner_key(utc_now())
    excluded = speakers_client_ids(bubble.speaker, owner_key, shell.clients.list_clients())
    shell.broadcaster.broadcast_bubble(bubble.model_dump(mode="json"), excluded)
    return "", HTTP_NO_CONTENT


def chats_activity_route() -> ResponseReturnValue:
    """What every chat is doing, as the chat app lists them: kept for the windows that connect later, and broadcast
    to the ones connected now; loopback only."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    report = parse_request_body(ChatsActivityReport)
    shell = _shell()
    shell.chats_activity.replace(report)
    shell.broadcaster.broadcast_chats_activity(report.model_dump(mode="json"))
    return "", HTTP_NO_CONTENT


# Section 5: stop, start, and quit of an app


def _lifecycle(name: str, action: AppLifecycleAction) -> ResponseReturnValue:
    refusal = _refuse_if_preview()
    if refusal is not None:
        return refusal
    shell = _shell()
    entry = _entry_or_raise(name)
    program = _stoppable_program_or_raise(shell, entry)
    try:
        match action:
            case AppLifecycleAction.STOP:
                shell.lifecycle.stop_app(name)
            case AppLifecycleAction.START:
                if shell.lifecycle.wake(name) is ParkedPageKind.FAILED:
                    return detail_response(
                        f"App {name!r} (program {program!r}) could not be started", HTTP_BAD_GATEWAY
                    )
            case _ as unreachable:
                assert_never(unreachable)
    except SupervisorProgramActionError as e:
        return detail_response(str(e), HTTP_BAD_GATEWAY)
    refreshed = shell.inventory.entry(name)
    return model_response(
        AppRunningState(name=name, is_running=refreshed.is_running if refreshed is not None else False)
    )


def _stoppable_program_or_raise(shell: ShellState, entry: AppInventoryEntry) -> str:
    """The program the workspace may act on for the app; raises AppLifecycleRefusedError (a 400) for an app with no
    supervised program, a critical one, or a row inside a critical app's program."""
    name = str(entry.row.name)
    if not entry.row.program:
        raise AppLifecycleRefusedError(
            f"App {name!r} has no supervised program registered, so it cannot be stopped or started from the workspace"
        )
    program = stoppable_program_of(entry, shell.inventory.entries())
    if program is None:
        raise AppLifecycleRefusedError(
            f"App {name!r} is critical to the workspace and cannot be stopped or started here"
        )
    return program


def stop_app(name: str) -> ResponseReturnValue:
    """Stop an app's program; refused for a critical app or one with no supervised program, and in a preview."""
    return _lifecycle(name, AppLifecycleAction.STOP)


def quit_app(name: str) -> ResponseReturnValue:
    """``POST /api/apps/<name>/quit``: close every window of the app, then stop it; refused as a stop is."""
    refusal = _refuse_if_preview()
    if refusal is not None:
        return refusal
    shell = _shell()
    entry = _entry_or_raise(name)
    _stoppable_program_or_raise(shell, entry)
    try:
        shell.quit_app(name)
    except SupervisorProgramActionError as e:
        return detail_response(str(e), HTTP_BAD_GATEWAY)
    refreshed = shell.inventory.entry(name)
    return model_response(
        AppRunningState(name=name, is_running=refreshed.is_running if refreshed is not None else False)
    )


def start_app(name: str) -> ResponseReturnValue:
    """Start a stopped app's program and answer whether it is running; refused as a stop is."""
    return _lifecycle(name, AppLifecycleAction.START)


# Section 5.5: clients and the inventory


def list_clients() -> ResponseReturnValue:
    """Every client known to the workspace (a browser or desktop that opened it), with whether it is connected now,
    who it arrived as, and the windows it shows: the inventory's client objects."""
    shell = _shell()
    return model_response(ClientsListing(clients=tuple(inventory_clients(shell, shell.list_desktops()))))


def inventory_route() -> ResponseReturnValue:
    """The one document of everything the workspace shows: its name, its desktops, its apps, and its clients."""
    return model_response(inventory_document(_shell()))


def set_client_entry(client_id: str, app: str) -> ResponseReturnValue:
    """How one client shows one pinned entry (pinned-taskbar-entries plan section 5.3): the app must be pinned, and
    the style plain or the one its pin declares."""
    body = parse_request_body(EntryPresentation)
    shell = _shell()
    entry = _entry_or_raise(app)
    pin = entry.row.pin
    if pin is None or entry.row.internal:
        raise InvalidShellValueError(f"App {app!r} declares no pinned entry")
    if body.style is not PinStyle.PLAIN and body.style is not pin.style:
        raise InvalidShellValueError(
            f"App {app!r} offers the plain style and {pin.style.value!r}, not {body.style.value!r}"
        )
    record = shell.set_client_entry_presentation(ClientId(client_id), AppName(app), body)
    return model_response(client_view(record, str(record.id) in shell.broadcaster.connected_client_ids()))


def record_client_shown(client_id: str) -> ResponseReturnValue:
    """What a client's phone layout now shows (the phone plan's shown history): a window some desktop holds, or
    ``null`` for its home grid; answers the client record. Only the phone layout reports here, so the owner's report
    also sets the ``phone_layout_used`` marker."""
    body = parse_request_body(ClientShownRequest)
    shell = _shell()
    record = shell.record_client_shown(ClientId(client_id), body.window_id)
    if is_owner_participant(request_identity()):
        set_onboarding_marker(Marker.PHONE_LAYOUT_USED)
    return model_response(client_view(record, str(record.id) in shell.broadcaster.connected_client_ids()))


def record_client_viewport(client_id: str) -> ResponseReturnValue:
    """The backdrop size a client's desktop layout reports (the multiplayer spec, section 8.3): what a window
    viewing one of the client's desktops draws its layout at; answers the client record."""
    body = parse_request_body(Viewport)
    shell = _shell()
    record = shell.record_client_viewport(ClientId(client_id), body)
    return model_response(client_view(record, str(record.id) in shell.broadcaster.connected_client_ids()))


# Section 5.6: the embedder-message relay


def relay_embedder_message() -> ResponseReturnValue:
    """Deliver a message this client's page received, from the Imbue Studio chrome or from an app's frame, to every
    app registered for its type: posted to a ``path`` handler's route, or shown as the page a ``show`` handler builds.
    200 when every app took it, 502 with each app's answer and a ``detail`` naming the ones that did not, 404 when no
    app handles the type. Refused in a preview, whose copied registry names the live app of every sibling not
    previewed."""
    refusal = _refuse_if_preview()
    if refusal is not None:
        return refusal
    relayed = parse_request_body(EmbedderMessageRelayRequest)
    # Read first, so a header that does not parse refuses the relay rather than reaching an app.
    request_identity()
    rows = [entry.row for entry in _shell().inventory.entries()]
    forwarded = forwarded_messages(rows, relayed, request.headers.get(IDENTITY_HEADER))
    pages = shown_pages(rows, relayed)
    if not forwarded and not pages:
        raise NoMessageHandlerError(f"Nothing in this workspace handles {str(relayed.type)!r}")
    deliveries = [deliver_forwarded_message(message) for message in forwarded]
    deliveries += [_show_relayed_page(page, relayed) for page in pages]
    logger.info(
        "Relayed {} from {} for client {} to {}",
        relayed.type,
        relayed.sender,
        relayed.client_id,
        ", ".join(f"{delivery.app} ({delivery.status})" for delivery in deliveries),
    )
    views = tuple(message_delivery_view(delivery) for delivery in deliveries)
    undelivered = [delivery for delivery in deliveries if not delivery.is_delivered]
    if not undelivered:
        return model_response(EmbedderMessageRelayResponse(type=str(relayed.type), deliveries=views, detail=None))
    detail = "; ".join(f"{delivery.app} did not take it: {delivery.detail}" for delivery in undelivered)
    return model_response(
        EmbedderMessageRelayResponse(type=str(relayed.type), deliveries=views, detail=detail), HTTP_BAD_GATEWAY
    )


def _show_relayed_page(shown: ShownPage, relayed: EmbedderMessageRelayRequest) -> MessageDelivery:
    """Run the ``show`` op for one ``show`` handler's page, as the declaring app, for the client whose page received
    the message, starting the app first when the relay asks for that; a page that cannot be built or shown is that
    app's failed delivery, reported with the op's reason."""
    if shown.page is None:
        return MessageDelivery(app=shown.app, status=None, detail=shown.refusal, is_delivered=False)
    if relayed.is_app_started_first:
        _shell().bring_up_stopped_app(shown.app)
    requester = OpRequester(app=shown.app, marker="")
    try:
        result = show_page_for_client(
            _shell(),
            shown.app,
            shown.page,
            shown.showing,
            relayed.client_id,
            requester,
            is_reloaded_when_raised=shown.is_reloaded_when_raised,
        )
    except ShellError as e:
        logger.warning("Could not show {} of {} for {}: {}", shown.page, shown.app, relayed.type, e)
        return MessageDelivery(app=shown.app, status=None, detail=str(e), is_delivered=False)
    return MessageDelivery(
        app=shown.app,
        status=HTTP_OK,
        detail="",
        is_delivered=True,
        shown=result.outcome,
        window_id=result.window_id,
        has_no_desktop_window=result.has_no_desktop_window,
    )


# The update notice: the rollback point the update-app careful flow's apply kept


def pending_update() -> ResponseReturnValue:
    """The kept rollback point of the last careful-flow apply as ``notice``, which is ``null`` when there is none."""
    return model_response(PendingUpdateResponse(notice=_shell().update_notice.current()))


def confirm_pending_update() -> ResponseReturnValue:
    """ "Everything seems good", or Close on a settled notice: drop the record, and the kept copies with it when no
    rollback ran (a failed rollback's copies stay for an agent). Refused in a preview, which owns no live state."""
    refusal = _refuse_if_preview()
    if refusal is not None:
        return refusal
    _shell().update_notice.confirm()
    return "", HTTP_NO_CONTENT


def rollback_pending_update() -> ResponseReturnValue:
    """ "Roll back": start the rollback detached and answer once it is under way, with its first progress in the
    record; the rest of its progress and its outcome follow on the socket."""
    refusal = _refuse_if_preview()
    if refusal is not None:
        return refusal
    _shell().update_notice.launch_rollback()
    return model_response(UpdateRollbackStarted(detail="The rollback has started."), HTTP_ACCEPTED)


# Section 8: the agent-facing op route


def layout_broadcast() -> ResponseReturnValue:
    """Run one layout verb for an agent inside the workspace (open, show, place, close, refresh, ...); loopback only."""
    refusal = require_loopback()
    if refusal is not None:
        return refusal
    try:
        body = json.loads(request.get_data())
    except ValueError as e:
        logger.opt(exception=e).warning("layout broadcast received invalid JSON body")
        return detail_response("Invalid JSON in request body", HTTP_BAD_REQUEST)
    op_body = parse_op_body(body)
    started_at = time.monotonic()
    cpu_started_at = time.thread_time()
    try:
        return dispatch_desktop_op(_shell(), op_body)
    finally:
        elapsed = time.monotonic() - started_at
        if elapsed > SHELL_REQUEST_SLOW_SECONDS:
            # Little of it on CPU means the op waited (on the state lock, the disk, or a starved process), not computed.
            logger.warning(
                "Ran layout op {} slowly, in {:.1f}s, {:.2f}s of it on CPU",
                op_body.op,
                elapsed,
                time.thread_time() - cpu_started_at,
            )


def get_tour() -> ResponseReturnValue:
    """Whether the show-around tour has run in this workspace, the card an earlier release's tour was to resume at,
    whether it is finished, and whether the onboarding checklist has been put on screen."""
    return model_response(get_state().shell.tour.read())


def set_tour() -> ResponseReturnValue:
    """Record that the tour has run, whether it is finished, and whether the checklist has been put
    on screen (or clear them, ``is_checklist_offered`` false included, so a fresh visit offers the checklist again).
    A record written finished also sets the ``tour_finished`` marker."""
    get_state().shell.tour.write(parse_request_body(TourProgress))
    return model_response(get_state().shell.tour.read())


def get_resource_gauge() -> ResponseReturnValue:
    """The tray's resource gauge: the user's settings, the latest reading of each resource, and the raised warnings."""
    return model_response(get_state().shell.resource_gauge.view())


def set_resource_gauge_settings() -> ResponseReturnValue:
    """Keep the gauge's settings (when it is shown, and each warning level), answering the gauge as it now stands.
    The warnings notify the owner, so the settings are the owner's alone."""
    if not request_identity().owner:
        return detail_response("only the workspace's owner changes the resource gauge's settings", HTTP_FORBIDDEN)
    return model_response(get_state().shell.resource_gauge.update_settings(parse_request_body(ResourceGaugeSettings)))


def register_shell_routes(application: Flask) -> None:
    """Register every shell route of desktop contracts.md sections 5, 6, and 8 on ``application``."""
    application.register_error_handler(ShellError, _answer_shell_error)
    application.register_error_handler(InvalidLayoutValueError, _answer_layout_value_error)
    application.register_error_handler(InvalidIdentityValueError, _answer_layout_value_error)
    register_desktop_routes(application)
    register_theme_routes(application)
    application.add_url_rule(
        CLIENT_ACTIVITY_ROUTE,
        view_func=client_activity_route,
        methods=["POST"],
        endpoint="client_activity_route",
    )
    application.add_url_rule(
        PROVIDER_ACTIVITY_ROUTE,
        view_func=provider_activity_route,
        methods=["POST"],
        endpoint="provider_activity_route",
    )
    application.add_url_rule(
        FIRST_CHAT_ACTIVITY_ROUTE,
        view_func=first_chat_activity_route,
        methods=["POST"],
        endpoint="first_chat_activity_route",
    )
    application.add_url_rule(
        ONBOARDING_ACTIVITY_ROUTE,
        view_func=onboarding_activity_route,
        methods=["POST"],
        endpoint="onboarding_activity_route",
    )
    application.add_url_rule(BUBBLES_ROUTE, view_func=bubbles_route, methods=["POST"], endpoint="bubbles_route")
    application.add_url_rule(
        CHATS_ACTIVITY_ROUTE, view_func=chats_activity_route, methods=["POST"], endpoint="chats_activity_route"
    )
    application.add_url_rule(
        "/api/updates/pending",
        view_func=pending_update,
        methods=["GET"],
        endpoint="pending_update",
    )
    application.add_url_rule(
        "/api/updates/pending/confirm",
        view_func=confirm_pending_update,
        methods=["POST"],
        endpoint="confirm_pending_update",
    )
    application.add_url_rule(
        "/api/updates/pending/rollback",
        view_func=rollback_pending_update,
        methods=["POST"],
        endpoint="rollback_pending_update",
    )
    application.add_url_rule(TOUR_ROUTE, view_func=get_tour, methods=["GET"], endpoint="get_tour")
    application.add_url_rule(TOUR_ROUTE, view_func=set_tour, methods=["POST"], endpoint="set_tour")
    application.add_url_rule(
        RESOURCE_GAUGE_ROUTE, view_func=get_resource_gauge, methods=["GET"], endpoint="get_resource_gauge"
    )
    application.add_url_rule(
        RESOURCE_GAUGE_SETTINGS_ROUTE,
        view_func=set_resource_gauge_settings,
        methods=["POST"],
        endpoint="set_resource_gauge_settings",
    )
    application.add_url_rule(
        "/api/apps/<name>/stop",
        view_func=stop_app,
        methods=["POST"],
        endpoint="stop_app",
    )
    application.add_url_rule(
        "/api/apps/<name>/start",
        view_func=start_app,
        methods=["POST"],
        endpoint="start_app",
    )
    application.add_url_rule(
        "/api/apps/<name>/quit",
        view_func=quit_app,
        methods=["POST"],
        endpoint="quit_app",
    )
    application.add_url_rule(CLIENTS_ROUTE, view_func=list_clients, methods=["GET"], endpoint="list_clients")
    application.add_url_rule(
        "/api/clients/<client_id>/entries/<app>",
        view_func=set_client_entry,
        methods=["POST"],
        endpoint="set_client_entry",
    )
    application.add_url_rule(
        "/api/clients/<client_id>/shown",
        view_func=record_client_shown,
        methods=["POST"],
        endpoint="record_client_shown",
    )
    application.add_url_rule(
        "/api/clients/<client_id>/viewport",
        view_func=record_client_viewport,
        methods=["POST"],
        endpoint="record_client_viewport",
    )
    application.add_url_rule(
        INVENTORY_ROUTE,
        view_func=inventory_route,
        methods=["GET"],
        endpoint="inventory_document",
    )
    application.add_url_rule(
        "/api/embedder-messages",
        view_func=relay_embedder_message,
        methods=["POST"],
        endpoint="relay_embedder_message",
    )
    application.add_url_rule(
        LAYOUT_OP_ROUTE,
        view_func=layout_broadcast,
        methods=["POST"],
        endpoint="layout_broadcast",
    )
