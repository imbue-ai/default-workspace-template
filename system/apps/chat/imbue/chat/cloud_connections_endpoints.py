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
one value, CLOUD, STUDIO, or null for a user who has yet to be asked, which the GET reads off the workspace's
switch and what the user last chose, and the PUT sets by writing both. Neither names a chat, and the PUT restarts nothing: an agent that is running
keeps what it started with until it next starts.

Kept out of server.py like the other endpoint modules; what it needs from the router -- a chat's
agent, restarting it, and sending it a message -- comes through the ``CloudConnectionsChatBridge``
(``cloud_connections_bridge``) the router puts on the app state.
"""

from __future__ import annotations

import os
from typing import Final

import httpx
from app_schema.api_schema import AlternateResponse
from app_schema.api_schema import RouteModels
from app_schema.api_schema import RouteTable
from app_schema.routes import error_response
from app_schema.routes import model_response
from app_schema.routes import parse_request_body
from flask import Flask
from flask import Response
from flask import request
from latchkey_access.gateway import GatewayAccess
from loguru import logger as _loguru_logger
from pydantic import Field
from workspace_layout.identity import IDENTITY_HEADER

from imbue.chat.agent_discovery import get_host_dir
from imbue.chat.cloud_connections import CloudConnectionsOffer
from imbue.chat.cloud_connections import ConnectorChoice
from imbue.chat.cloud_connections import NO_OFFER
from imbue.chat.cloud_connections import RequestedService
from imbue.chat.cloud_connections import is_workspace_shared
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

    choice: ConnectorChoice | None = Field(
        description="CLOUD when agents load their provider account's cloud connections as they start; STUDIO when "
        "they do not and the user chose so; None when they do not and the user has yet to be asked"
    )
    is_changeable: bool = Field(
        description="Whether CLOUD can be chosen here: never in a shared workspace or on a preview"
    )


class SetCloudConnectionsBody(FrozenModel):
    """Request body for PUT /api/cloud-connections."""

    choice: ConnectorChoice | None = Field(
        description="CLOUD to turn the workspace's cloud connections on, STUDIO to turn them off, and null to turn "
        "them off and have the next permission card ask again"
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
    return model_response(offer_for(agent_info, requested, is_workspace_shared()))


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

    403 for a visitor and in a shared workspace; 404 for an unknown chat; 400 for a chat whose harness or account
    has no cloud connections; 409 for a secondary chat, a chat already loading them, and a chat that is switching
    agents; 500 when the switch could not be written or the agent would not restart.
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
    connections = build_cloud_connections(agent_info.harness)
    provider_name = provider_name_of(agent_info)
    if connections is None or provider_name is None:
        return error_response("This chat's account has no cloud connections to turn on.", 400)
    if is_workspace_shared():
        return error_response("Cloud connections cannot be turned on in a shared workspace.", 403)
    try:
        is_enabled = connections.is_enabled(agent_info.agent_state_dir)
    except CloudConnectionsError as e:
        logger.warning("Could not tell whether chat {} loads its cloud connections: {}", chat_id, e)
        return error_response("The chat's cloud connections could not be turned on.", 500)
    if is_enabled:
        return error_response("This chat already uses its account's cloud connections.", 409)
    refusal = bridge.refuse_restart(chat_id, agent_info)
    if refusal is not None:
        return refusal

    try:
        connections.enable(agent_info.agent_state_dir)
    except CloudConnectionsError as e:
        logger.warning("Could not turn on the cloud connections of chat {}: {}", chat_id, e)
        return error_response("The chat's cloud connections could not be turned on.", 500)
    get_state().connector_choice.write(ConnectorChoice.CLOUD)
    logger.info("Turned on the {} cloud connections of chat {} (agent {})", provider_name, chat_id, agent_info.name)
    is_request_withdrawn = _withdraw_permission_request(body.request_id)
    try:
        queued_block = bridge.restart(chat_id, agent_info)
    except AgentRestartError as e:
        return error_response(str(e), 500)
    notice = format_cloud_connections_notice(provider_name, body.request_id)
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


def _choose(choice: ConnectorChoice | None) -> None:
    """Set the workspace's switch to match ``choice`` and keep the choice. Raises ``CloudConnectionsError`` when the
    switch cannot be written, with the earlier choice still kept."""
    set_switch(host_env_path_in(get_host_dir()), choice == ConnectorChoice.CLOUD)
    get_state().connector_choice.write(choice)


def _setting() -> CloudConnectionsSetting:
    """The setting as it stands. Raises ``CloudConnectionsError`` when the switch cannot be read.

    The switch is what agents read, so it decides: on is CLOUD whatever was recorded, and off is the recorded
    STUDIO or nothing.
    """
    state = get_state()
    if is_switch_on(host_env_path_in(get_host_dir())):
        choice: ConnectorChoice | None = ConnectorChoice.CLOUD
    elif state.connector_choice.read() == ConnectorChoice.STUDIO:
        choice = ConnectorChoice.STUDIO
    else:
        choice = None
    return CloudConnectionsSetting(choice=choice, is_changeable=not state.is_secondary and not is_workspace_shared())


def get_setting() -> Response:
    """GET /api/cloud-connections -- how the workspace connects services, for a settings page.

    ``choice`` is CLOUD when agents load their provider account's cloud connections as they start, STUDIO when
    the user chose to connect services through Imbue Studio, and null when they have yet to be asked.
    ``is_changeable`` says whether CLOUD can be chosen here. 403 for a visitor; 500 when the switch cannot be read.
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
    """PUT /api/cloud-connections -- choose how the workspace connects services, from a settings page.

    CLOUD turns the workspace's cloud connections on. STUDIO turns them off, and no permission card offers them.
    Null turns them off too and forgets the choice, so the next permission card for a connected service asks
    again. Each holds for every agent that starts from then on; no agent is restarted, so one that is running
    keeps what it started with until it next starts. Answers the setting as it now stands. 403 for a visitor, and
    for CLOUD in a shared workspace; 409 on a preview; 500 when the switch cannot be written.
    """
    forbidden = forbid_unless_owner()
    if forbidden is not None:
        return forbidden
    body = parse_request_body(SetCloudConnectionsBody)
    if get_state().is_secondary:
        return error_response("This is a preview of the chat; change the setting in the live chat.", 409)
    if body.choice == ConnectorChoice.CLOUD and is_workspace_shared():
        return error_response("Cloud connections cannot be turned on in a shared workspace.", 403)
    try:
        _choose(body.choice)
        setting = _setting()
    except CloudConnectionsError as e:
        logger.warning("Could not change the workspace's cloud connections setting: {}", e)
        return error_response("The cloud connections setting could not be changed.", 500)
    logger.info("Set how the workspace connects services to {} from its settings", body.choice)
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
