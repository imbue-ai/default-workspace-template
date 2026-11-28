"""The share gateway and the shell agree on what the hosted web client's page may call.

The gateway vouches for a request by the path it is for, the shell's request guard admits it by the route it
matches, and caddy answers the browser's permission check for the methods it names. Each lives in its own package
and imports nothing of the other's, so these hold them to one another. The same goes for the machine origin, which
the registration library names for the boot to write and the gateway names to guard.
"""

from app_manifest.primitives import RESERVED_APP_NAMES
from app_registration import forward_port
from imbue.system_interface.workspace_routes import (
    CHAT_MESSAGE_ROUTE,
    WORKSPACE_ROUTE_PREFIX,
    WORKSPACE_ROUTE_RULES,
    WORKSPACE_ROUTE_TABLE,
    workspace_route_rule,
)
from share_gateway.identity import RequesterIdentity, render_identity_header
from share_gateway.web_client import (
    MACHINE_ORIGIN_APP_NAME,
    WEB_CLIENT_ALLOWED_METHODS,
    WEB_CLIENT_MARK_FIELD,
    WEB_CLIENT_ROUTE_PATH_PREFIX,
)
from workspace_layout.identity import RequestIdentity, is_vouched_web_client_request


def test_the_gateway_vouches_for_paths_under_the_prefix_the_shell_serves_its_workspace_routes_at() -> (
    None
):
    assert WEB_CLIENT_ROUTE_PATH_PREFIX == f"{WORKSPACE_ROUTE_PREFIX}/"
    assert all(
        path.startswith(WEB_CLIENT_ROUTE_PATH_PREFIX)
        for _method, path in WORKSPACE_ROUTE_TABLE
    )


def test_the_request_guard_admits_the_web_client_to_the_rule_of_every_workspace_route() -> (
    None
):
    assert WORKSPACE_ROUTE_RULES == {
        workspace_route_rule(path) for _method, path in WORKSPACE_ROUTE_TABLE
    }
    assert all(
        rule.startswith(WEB_CLIENT_ROUTE_PATH_PREFIX) for rule in WORKSPACE_ROUTE_RULES
    )
    # The one route with a variable part, which the table and Flask spell differently.
    assert ("POST", CHAT_MESSAGE_ROUTE) in WORKSPACE_ROUTE_TABLE
    assert "/api/workspace/chats/<chat_id>/message" in WORKSPACE_ROUTE_RULES


def test_the_permission_check_allows_every_method_a_workspace_route_uses() -> None:
    allowed = set(WEB_CLIENT_ALLOWED_METHODS.split(", "))

    assert {method for method, _path in WORKSPACE_ROUTE_TABLE} <= allowed


def test_the_mark_the_gateway_stamps_is_the_one_the_request_guard_reads() -> None:
    requester = RequesterIdentity(
        user_id="user-owner-9c21", email="owner@example.com", is_owner=True
    )

    assert WEB_CLIENT_MARK_FIELD in RequestIdentity.model_fields
    assert (
        is_vouched_web_client_request(
            render_identity_header(requester, is_from_web_client=True)
        )
        is True
    )
    assert (
        is_vouched_web_client_request(
            render_identity_header(requester, is_from_web_client=False)
        )
        is False
    )


def test_the_row_the_boot_writes_is_the_origin_the_gateway_keeps_for_the_owner_and_no_app_may_take_its_name() -> (
    None
):
    assert MACHINE_ORIGIN_APP_NAME == forward_port.MACHINE_ORIGIN_NAME
    assert MACHINE_ORIGIN_APP_NAME in forward_port.RESERVED_NAMES
    assert MACHINE_ORIGIN_APP_NAME in RESERVED_APP_NAMES
