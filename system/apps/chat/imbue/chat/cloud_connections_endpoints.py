"""HTTP endpoints for `/api/chats/<chat_id>/cloud-connections`: the permission card's offer of the account's own
cloud connections, taking it, and turning it down.

The card asks the GET whether to make the offer for the service its request names, by the scope of
a service the gateway's catalog knows or by the domain of a custom one (``cloud_connections.offer_for``). Taking it is the POST: the workspace's switch for its
agents' cloud connections is turned on, the permission request is withdrawn from the gateway, the
chat's agent is restarted (an agent reads the switch only as it starts), and it is told what
happened in a notice the page draws no row for. The switch is written first and stays written
whatever follows, so a restart that fails here still takes effect on the agent's next start. Every
other agent in the workspace gets the connections of its own account when it next starts too.

The offer is put to the user once, in a dialog ahead of the request's own review. Turning it down is the other
POST: the choice to connect services through Imbue Studio is kept (``ConnectorChoiceStore``), the switch is turned
off if another chat had turned it on, and no card of the workspace makes the offer again.

`/api/cloud-connections` is the same choice as a setting, for a settings page outside the chat (Imbue Studio's):
on or off. The GET reads the workspace's switch, and the PUT writes it and keeps the choice that goes with it, so
turning it off there also ends the offer. Neither names a chat, and the PUT restarts nothing: an agent that is running
keeps what it started with until it next starts.

Kept out of server.py like the other endpoint modules; what it needs from the router -- a chat's
agent, restarting it, and sending it a message -- comes through the ``CloudConnectionsChatBridge``
(``cloud_connections_bridge``) the router puts on the app state.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Final

import httpx
from flask import Flask
from flask import Response
from flask import request
from latchkey_access.gateway import GatewayAccess
from loguru import logger as _loguru_logger
from pydantic import Field
from workspace_layout.identity import IDENTITY_HEADER

from imbue.app_sdk.api_schema import AlternateResponse
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import get_host_dir
from imbue.chat.cloud_connections import CloudConnectionsOffer
from imbue.chat.cloud_connections import ConnectorChoice
from imbue.chat.cloud_connections import NO_OFFER
from imbue.chat.cloud_connections import RequestedService
from imbue.chat.cloud_connections import offer_for
from imbue.chat.cloud_connections import provider_name_of
from imbue.chat.cloud_connections_bridge import ChatSendRefusedError
from imbue.chat.cloud_connections_bridge import CloudConnectionsChatBridge
from imbue.chat.harnesses.agent_env import host_env_path_in
from imbue.chat.harnesses.cloud_connections import CloudConnectionsError
from imbue.chat.harnesses.cloud_connections import is_switch_on
from imbue.chat.harnesses.cloud_connections import set_switch
from imbue.chat.harnesses.message_display import format_cloud_connections_notice
from imbue.chat.harnesses.registry import build_cloud_connections
from imbue.chat.identity import forbid_unless_owner
from imbue.chat.identity import is_owner_identity
from imbue.chat.latchkey_endpoints import resolve_scope_service_names
from imbue.chat.models import AgentRestartError
from imbue.chat.models import ConvergingResponse
from imbue.chat.primitives import ChatId
from imbue.chat.state import get_state
from imbue.imbue_common.frozen_model import FrozenModel

logger = _loguru_logger

OFFER_ROUTE: Final[str] = "/api/chats/<chat_id>/cloud-connections"
ENABLE_ROUTE: Final[str] = "/api/chats/<chat_id>/cloud-connections/enable"
DECLINE_ROUTE: Final[str] = "/api/chats/<chat_id>/cloud-connections/decline"
SETTING_ROUTE: Final[str] = "/api/cloud-connections"
_SCOPE_PARAMETER: Final[str] = "scope"
_DOMAIN_PARAMETER: Final[str] = "domain"
_MCP_ENDPOINT_PARAMETER: Final[str] = "mcp_endpoint"
# A request filed for any of the user's devices is addressed the same way when it is withdrawn.
_DEVICE_HEADER: Final[str] = "X-Latchkey-Device"
_ANY_DEVICE: Final[str] = "*"


class EnableCloudConnectionsBody(FrozenModel):
    """Request body for POST /api/chats/{chat_id}/cloud-connections/enable."""

    # The id goes into the gateway path that withdraws the request, so it is held to an id's shape.
    request_id: str = Field(
        min_length=1, pattern=r"^[A-Za-z0-9_-]+$", description="The permission request the offer was made on"
    )


class EnableCloudConnectionsResponse(FrozenModel):
    """What taking the offer did, beyond turning the workspace's switch on and restarting the chat's agent."""

    is_request_withdrawn: bool = Field(description="Whether the permission request was removed from the gateway")
    is_notice_delivered: bool = Field(description="Whether the restarted agent was told what happened")


class DeclineCloudConnectionsResponse(FrozenModel):
    """The choice the workspace now keeps."""

    choice: ConnectorChoice = Field(description="What is recorded as the user's choice")


class CloudConnectionsSetting(FrozenModel):
    """The workspace's cloud connections as a setting."""

    is_enabled: bool = Field(
        description="Whether agents load their provider account's cloud connections as they start"
    )


class SetCloudConnectionsBody(FrozenModel):
    """Request body for PUT /api/cloud-connections."""

    is_enabled: bool = Field(
        description="True to turn the workspace's cloud connections on; False to turn them off, after which no "
        "permission card offers them"
    )


class CloudConnectionsBridgeMissingError(RuntimeError):
    """Raised when a route runs on an app whose router never attached its bridge."""


def _bridge() -> CloudConnectionsChatBridge:
    bridge = get_state().cloud_connections_bridge
    if bridge is None:
        raise CloudConnectionsBridgeMissingError("The cloud-connection routes have no chat bridge attached")
    return bridge


def _chat_not_found(chat_id: str) -> Response:
    return error_response(f"Chat '{chat_id}' not found", 404)


def _service_names_of(scope: str) -> tuple[str, ...]:
    """What the gateway's catalog calls the service behind ``scope``; nothing when it cannot be asked."""
    gateway = GatewayAccess.from_environ(os.environ)
    if gateway is None:
        return ()
    state = get_state()
    try:
        with state.latchkey_lock:
            return resolve_scope_service_names(
                state.latchkey_http_client, gateway, scope, state.latchkey_catalog_cache
            )
    except httpx.HTTPError as e:
        logger.warning("Could not look up the service of scope {!r} for a cloud-connections offer: {}", scope, e)
        return ()


def _requested_service() -> RequestedService | None:
    """What the card's request asks to reach, from the query: a catalog scope, or a custom service's domain."""
    scope = request.args.get(_SCOPE_PARAMETER, "").strip()
    if scope:
        names = _service_names_of(scope)
        return RequestedService(names=names) if names else None
    domain = request.args.get(_DOMAIN_PARAMETER, "").strip()
    if not domain:
        return None
    return RequestedService(domain=domain, mcp_endpoint=request.args.get(_MCP_ENDPOINT_PARAMETER, "").strip() or None)


def get_offer(chat_id: str) -> Response:
    """GET /api/chats/{chat_id}/cloud-connections?scope=... or ?domain=...&mcp_endpoint=... -- whether the card of
    a request makes the offer.

    ``scope`` is what a request for a service the gateway's catalog knows names; ``domain`` is what a request for a
    custom service names, with ``mcp_endpoint`` when it connects the service's own MCP server. Never offered to a
    visitor, on a secondary chat, for a scope the gateway's catalog does not know, or once the user has chosen to
    connect services through Imbue Studio.
    """
    agent_info = _bridge().find_agent(chat_id)
    if agent_info is None:
        return _chat_not_found(chat_id)
    state = get_state()
    if state.is_secondary or not is_owner_identity(request.headers.get(IDENTITY_HEADER)):
        return model_response(NO_OFFER)
    if state.connector_choice.read() == ConnectorChoice.STUDIO:
        return model_response(NO_OFFER)
    requested = _requested_service()
    if requested is None:
        return model_response(NO_OFFER)
    return model_response(offer_for(agent_info, requested))


def _withdraw_permission_request(request_id: str) -> bool:
    """Remove a pending permission request from the gateway, which tells Imbue Studio it is gone; False when it stays."""
    gateway = GatewayAccess.from_environ(os.environ)
    if gateway is None:
        logger.warning("Could not withdraw permission request {}: no latchkey gateway is configured", request_id)
        return False
    headers = {**gateway.headers(), _DEVICE_HEADER: _ANY_DEVICE}
    try:
        response = get_state().latchkey_http_client.delete(
            gateway.url(f"/permission-requests/{request_id}"), headers=headers
        )
    except httpx.HTTPError as e:
        logger.warning("Could not withdraw permission request {}: {}", request_id, e)
        return False
    if response.is_success:
        return True
    logger.warning(
        "Could not withdraw permission request {}: the gateway answered {}", request_id, response.status_code
    )
    return False


def _send(chat_id: str, text: str, what: str) -> bool:
    try:
        _bridge().send(chat_id, text)
    except ChatSendRefusedError as e:
        logger.warning("{} did not reach chat {} after its cloud connections were turned on: {}", what, chat_id, e)
        return False
    return True


def enable(chat_id: str) -> Response:
    """POST /api/chats/{chat_id}/cloud-connections/enable -- take the offer the card of ``request_id`` made.

    403 for a visitor; 404 for an unknown chat; 400 for a chat whose harness or account
    has no cloud connections; 409 for a secondary chat, a chat already loading them, and a chat that is switching
    agents; 500 when the switch could not be written or the agent would not restart. A card a previous recurrence of
    the chat left pending is a late answer: the switch is turned on and the request withdrawn, and no agent is
    restarted or told, whatever the chat's agent loads.
    """
    forbidden = forbid_unless_owner()
    if forbidden is not None:
        return forbidden
    body = parse_request_body(EnableCloudConnectionsBody)
    if get_state().is_secondary:
        return error_response("This is a preview of the chat; turn the connections on in the live chat.", 409)
    bridge = _bridge()
    agent_info = bridge.find_agent(chat_id)
    if agent_info is None:
        return _chat_not_found(chat_id)
    if get_state().agent_manager.is_request_of_a_previous_recurrence(ChatId(chat_id), body.request_id):
        return _take_offer(chat_id, agent_info, body.request_id, None)
    return bridge.restarting(
        chat_id, lambda current_agent, restart: _take_offer(chat_id, current_agent, body.request_id, restart)
    )


def _take_offer(chat_id: str, agent_info: AgentInfo, request_id: str, restart: Callable[[], str] | None) -> Response:
    """Turn the connections on for the card of ``request_id``, withdraw the request, restart ``agent_info`` with
    ``restart`` and tell it. ``restart`` is None for a late answer, which restarts and tells no agent, whatever
    ``agent_info`` loads."""
    connections = build_cloud_connections(agent_info.harness)
    provider_name = provider_name_of(agent_info)
    if connections is None or provider_name is None:
        return error_response("This chat's account has no cloud connections to turn on.", 400)
    if restart is not None:
        try:
            is_enabled = connections.is_enabled(agent_info.agent_state_dir)
        except CloudConnectionsError as e:
            logger.warning("Could not tell whether chat {} loads its cloud connections: {}", chat_id, e)
            return error_response("The chat's cloud connections could not be turned on.", 500)
        if is_enabled:
            return error_response("This chat already uses its account's cloud connections.", 409)
        refusal = _bridge().refuse_restart(chat_id, agent_info)
        if refusal is not None:
            return refusal

    try:
        connections.enable(agent_info.agent_state_dir)
    except CloudConnectionsError as e:
        logger.warning("Could not turn on the cloud connections of chat {}: {}", chat_id, e)
        return error_response("The chat's cloud connections could not be turned on.", 500)
    get_state().connector_choice.write(ConnectorChoice.CLOUD)
    logger.info("Turned on the {} cloud connections of chat {} (agent {})", provider_name, chat_id, agent_info.name)
    is_request_withdrawn = _withdraw_permission_request(request_id)
    if restart is None:
        logger.info(
            "Request {} is a previous recurrence's: chat {} is neither restarted nor told", request_id, chat_id
        )
        return model_response(
            EnableCloudConnectionsResponse(is_request_withdrawn=is_request_withdrawn, is_notice_delivered=False)
        )
    try:
        queued_block = restart()
    except AgentRestartError as e:
        return error_response(str(e), 500)
    notice = format_cloud_connections_notice(provider_name, request_id)
    is_notice_delivered = _send(chat_id, notice, "The notice")
    if queued_block:
        _send(chat_id, queued_block, "The queued messages")
    return model_response(
        EnableCloudConnectionsResponse(
            is_request_withdrawn=is_request_withdrawn, is_notice_delivered=is_notice_delivered
        )
    )


def decline_offer(chat_id: str) -> Response:
    """POST /api/chats/{chat_id}/cloud-connections/decline -- turn the offer down, for the whole workspace.

    Records that the user chose to connect services through Imbue Studio, after which no card makes the offer,
    and turns the workspace's switch off if another chat had turned it on. The permission request the offer was
    made on is left as it is, for the user to review. 403 for a visitor; 404 for an unknown chat; 409 for a
    secondary chat; 500 when the switch cannot be written, with nothing recorded.
    """
    forbidden = forbid_unless_owner()
    if forbidden is not None:
        return forbidden
    state = get_state()
    if state.is_secondary:
        return error_response("This is a preview of the chat; choose in the live chat.", 409)
    if _bridge().find_agent(chat_id) is None:
        return _chat_not_found(chat_id)
    try:
        _choose(ConnectorChoice.STUDIO)
    except CloudConnectionsError as e:
        logger.warning("Could not turn the workspace's cloud connections off for chat {}: {}", chat_id, e)
        return error_response("The choice could not be recorded.", 500)
    logger.info("Recorded the choice to connect services through Imbue Studio (made on chat {})", chat_id)
    return model_response(DeclineCloudConnectionsResponse(choice=ConnectorChoice.STUDIO))


def _choose(choice: ConnectorChoice) -> None:
    """Set the workspace's switch to match ``choice`` and keep the choice. Raises ``CloudConnectionsError`` when the
    switch cannot be written, with the earlier choice still kept."""
    set_switch(host_env_path_in(get_host_dir()), choice == ConnectorChoice.CLOUD)
    get_state().connector_choice.write(choice)


def _setting() -> CloudConnectionsSetting:
    """The setting as it stands: the switch agents read. Raises ``CloudConnectionsError`` when it cannot be read."""
    return CloudConnectionsSetting(is_enabled=is_switch_on(host_env_path_in(get_host_dir())))


def get_setting() -> Response:
    """GET /api/cloud-connections -- whether the workspace's agents load their accounts' cloud connections.

    For a settings page: ``is_enabled`` is the workspace's switch. Off covers both a user who chose to connect services through Imbue Studio and one who has yet
    to be asked. 403 for a visitor; 500 when the switch cannot be read.
    """
    forbidden = forbid_unless_owner()
    if forbidden is not None:
        return forbidden
    try:
        return model_response(_setting())
    except CloudConnectionsError as e:
        logger.warning("Could not read the workspace's cloud connections setting: {}", e)
        return error_response("The cloud connections setting could not be read.", 500)


def put_setting() -> Response:
    """PUT /api/cloud-connections -- turn the workspace's cloud connections on or off, from a settings page.

    Turning them off is the user's choice to connect services through Imbue Studio, the same as making it in the
    chat's dialog: it is kept, and no permission card offers the connectors, even for a user the dialog never
    asked. Either holds for every agent that starts from then on; no agent is restarted, so one that is running
    keeps what it started with until it next starts. Answers the setting as it now stands. 403 for a visitor; 409 on a
    preview; 500 when the switch cannot be written.
    """
    forbidden = forbid_unless_owner()
    if forbidden is not None:
        return forbidden
    body = parse_request_body(SetCloudConnectionsBody)
    if get_state().is_secondary:
        return error_response("This is a preview of the chat; change the setting in the live chat.", 409)
    try:
        _choose(ConnectorChoice.CLOUD if body.is_enabled else ConnectorChoice.STUDIO)
        setting = _setting()
    except CloudConnectionsError as e:
        logger.warning("Could not change the workspace's cloud connections setting: {}", e)
        return error_response("The cloud connections setting could not be changed.", 500)
    logger.info("Turned the workspace's cloud connections {} from its settings", "on" if body.is_enabled else "off")
    return model_response(setting)


ROUTE_TABLE: Final[RouteTable] = {
    ("GET", "/api/chats/{chat_id}/cloud-connections"): RouteModels(response_model=CloudConnectionsOffer),
    ("POST", "/api/chats/{chat_id}/cloud-connections/enable"): RouteModels(
        request_model=EnableCloudConnectionsBody,
        response_model=EnableCloudConnectionsResponse,
        alternate_responses=(AlternateResponse(status=409, model=ConvergingResponse),),
    ),
    ("POST", "/api/chats/{chat_id}/cloud-connections/decline"): RouteModels(
        response_model=DeclineCloudConnectionsResponse
    ),
    ("GET", "/api/cloud-connections"): RouteModels(response_model=CloudConnectionsSetting),
    ("PUT", "/api/cloud-connections"): RouteModels(
        request_model=SetCloudConnectionsBody, response_model=CloudConnectionsSetting
    ),
}


def register_routes(application: Flask) -> None:
    """Wire the cloud-connection endpoints onto the Flask application.

    The router attaches its :class:`CloudConnectionsChatBridge` to the app state before any serves a request.
    """
    application.add_url_rule(OFFER_ROUTE, view_func=get_offer, methods=["GET"])
    application.add_url_rule(ENABLE_ROUTE, view_func=enable, methods=["POST"])
    application.add_url_rule(DECLINE_ROUTE, view_func=decline_offer, methods=["POST"])
    application.add_url_rule(SETTING_ROUTE, view_func=get_setting, methods=["GET"])
    application.add_url_rule(SETTING_ROUTE, view_func=put_setting, methods=["PUT"])
