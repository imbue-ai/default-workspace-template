"""HTTP endpoint for `/api/latchkey/*`.

Resolves a latchkey permission scope (e.g. ``slack-api``) to its catalog entry
-- the human-readable service name plus per-permission descriptions -- by
querying the latchkey gateway's per-service catalog endpoint
(``GET /permissions/available/<service>``, the same one agents use). The chat
app's backend runs inside the agent container, so it inherits the agent's
gateway address and credentials from the environment and is authorized for that
per-service endpoint.

The frontend calls this to label a permission-request card with the real service
name and to show permission descriptions, rather than bundling a copy of the
gateway catalog that would drift over time.

The gateway calls are synchronous: resolving one scope is one or two sequential
catalog lookups with no concurrency to exploit, and the rest of this inner chat
interface is plain sync request handlers, so a sync ``httpx.Client`` keeps it
simple. A gateway that can't be reached or answers with an error status is
surfaced to the frontend as a 502 (distinct from a genuine 404 "no such scope"),
rather than being swallowed.
"""

from __future__ import annotations

import os
from typing import Any
from typing import Final

import httpx
from flask import Flask
from flask import Response
from latchkey_access.gateway import GatewayAccess
from loguru import logger as _loguru_logger

from imbue.app_sdk.api_schema import AlternateResponse
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.chat.models import LatchkeyGatewayUnconfiguredResponse
from imbue.chat.models import LatchkeyPermissionInfo
from imbue.chat.models import LatchkeyScopeInfo
from imbue.chat.state import get_state

logger = _loguru_logger

# Per-service catalog responses are cached (on the app's ``ChatAppState``)
# keyed by service name; ``None`` records a 404 so a non-service scope-prefix
# isn't re-requested.
ServiceCatalog = tuple[dict[str, Any], ...]
CatalogCache = dict[str, ServiceCatalog | None]

SCOPE_INFO_ROUTE: Final[str] = "/api/latchkey/scopes/<scope>"


def candidate_services(scope: str) -> list[str]:
    """The service-name candidates for a scope, longest hyphen-prefix first.

    The gateway catalog is keyed by raw service name (``slack``,
    ``google-gmail``, ``github``), and a scope is always that key plus a
    transport suffix (``slack-api``, ``google-gmail-api``, ``github-rest-api``).
    So the service is one of the scope's hyphen-prefixes; trying the longest
    first finds it in one or two requests and disambiguates the awkward case
    ``github-rest-api`` -> ``github`` (not ``github-rest``).
    """
    parts = scope.split("-")
    return ["-".join(parts[:count]) for count in range(len(parts), 0, -1)]


def _get_service_catalog(
    client: httpx.Client,
    gateway: GatewayAccess,
    service: str,
    cache: CatalogCache,
) -> ServiceCatalog | None:
    """Fetch (and cache) the gateway's catalog entries for one service.

    Returns the entries, or ``None`` when the gateway has no such service (a
    404 -- expected while walking the scope's service-name candidates). Raises
    ``httpx.HTTPError`` when the gateway can't be reached or answers with a
    non-404 error status, so the caller can surface a 502 rather than a
    misleading 404. Only a definitive 404 is cached; an error propagates
    uncached so a later request can retry.
    """
    if service in cache:
        return cache[service]
    response = client.get(gateway.url(f"/permissions/available/{service}"), headers=gateway.headers())
    if response.status_code == 404:
        cache[service] = None
        return None
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        return None
    entries = tuple(entry for entry in data if isinstance(entry, dict))
    cache[service] = entries
    return entries


def _to_scope_info(scope: str, entry: dict[str, Any]) -> LatchkeyScopeInfo | None:
    """Build the response model from a catalog entry, pulling only the fields we
    expose (so extra gateway fields are tolerated). Returns ``None`` if the entry
    lacks a usable display name."""
    display_name = entry.get("display_name")
    if not isinstance(display_name, str) or not display_name:
        return None
    description = entry.get("description")
    raw_permissions = entry.get("permissions")
    permissions = tuple(
        LatchkeyPermissionInfo(
            name=permission["name"],
            description=permission.get("description") if isinstance(permission.get("description"), str) else None,
        )
        for permission in (raw_permissions if isinstance(raw_permissions, list) else [])
        if isinstance(permission, dict) and isinstance(permission.get("name"), str)
    )
    return LatchkeyScopeInfo(
        scope=scope,
        display_name=display_name,
        description=description if isinstance(description, str) else None,
        permissions=permissions,
    )


def _find_scope_entry(
    client: httpx.Client,
    gateway: GatewayAccess,
    scope: str,
    cache: CatalogCache,
) -> tuple[str, dict[str, Any]] | None:
    """The service whose catalog contains ``scope``, with the scope's entry there, or ``None``.

    Walks the scope's service-name candidates (longest prefix first). Propagates
    ``httpx.HTTPError`` from the gateway calls.
    """
    for service in candidate_services(scope):
        entries = _get_service_catalog(client, gateway, service, cache)
        if entries is None:
            continue
        for entry in entries:
            if entry.get("scope") == scope:
                return service, entry
    return None


def resolve_scope_info(
    client: httpx.Client,
    gateway: GatewayAccess,
    scope: str,
    cache: CatalogCache,
) -> LatchkeyScopeInfo | None:
    """Resolve a scope to its catalog entry via the gateway, or ``None``.

    Propagates ``httpx.HTTPError`` from the gateway calls.
    """
    found = _find_scope_entry(client, gateway, scope, cache)
    return None if found is None else _to_scope_info(scope, found[1])


def resolve_scope_service_names(
    client: httpx.Client,
    gateway: GatewayAccess,
    scope: str,
    cache: CatalogCache,
) -> tuple[str, ...]:
    """What the service behind a scope is called: its catalog key, then the display names its entry carries.

    Empty when the gateway's catalog has no such scope. Propagates ``httpx.HTTPError`` from the gateway calls.
    """
    found = _find_scope_entry(client, gateway, scope, cache)
    if found is None:
        return ()
    service, entry = found
    display_names = (entry.get("service_display_name"), entry.get("display_name"))
    return (service, *(name for name in display_names if isinstance(name, str) and name))


def get_scope_info(scope: str) -> Response:
    """GET /api/latchkey/scopes/{scope} -- catalog info for a permission scope.

    503 with ``LatchkeyGatewayUnconfiguredResponse`` when the gateway env isn't
    configured (e.g. running outside an agent container); 502 when the gateway
    can't be reached or errors; 404 when the scope isn't in the gateway catalog.
    """
    gateway = GatewayAccess.from_environ(os.environ)
    if gateway is None:
        return model_response(LatchkeyGatewayUnconfiguredResponse(detail="latchkey gateway is not configured"), 503)
    state = get_state()
    client: httpx.Client = state.latchkey_http_client
    cache: CatalogCache = state.latchkey_catalog_cache
    try:
        # Serialize concurrent resolves so two request threads don't both fetch
        # the same uncached service catalog.
        with state.latchkey_lock:
            info = resolve_scope_info(client, gateway, scope, cache)
    except httpx.HTTPError as error:
        logger.warning("latchkey gateway request for scope {!r} failed: {}", scope, error)
        return error_response("latchkey gateway request failed", 502)
    if info is None:
        return error_response(f"no catalog entry for scope {scope!r}", 404)
    return model_response(info)


ROUTE_TABLE: Final[RouteTable] = {
    ("GET", "/api/latchkey/scopes/{scope}"): RouteModels(
        response_model=LatchkeyScopeInfo,
        alternate_responses=(AlternateResponse(status=503, model=LatchkeyGatewayUnconfiguredResponse),),
    ),
}


def register_routes(application: Flask) -> None:
    """Wire `/api/latchkey/*` endpoints onto the Flask application."""
    application.add_url_rule(SCOPE_INFO_ROUTE, view_func=get_scope_info, methods=["GET"])
