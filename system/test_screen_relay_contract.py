"""The Screen service and the share gateway agree on how a relay credential is asked for.

The gateway mints a relay (TURN) credential only for a ``connect-info`` request that carries the relay query, and
the Screen service's broker sends that query only when a viewer needs relay servers. Each lives in its own package
and imports nothing of the other's, so these hold them to one another: the query, the bounds that let a mint end
inside the time the Screen service waits, and the broker against the gateway's own route.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from screen.brokers import (
    BROKER_TIMEOUT_SECONDS,
    ICE_SERVERS_TIMEOUT_SECONDS,
    SHARE_GATEWAY_RELAY_QUERY,
    ShareGatewayBroker,
)
from screen.connect_info import ICE_SERVERS_DEADLINE_SECONDS
from screen.data_types import IceServer
from share_gateway.assignment import RelayAssignment
from share_gateway.connect_info import RELAY_QUERY_PARAMETER
from share_gateway.handoff import JwksCache, SingleUseJtiRegistry
from share_gateway.materials import ShareMaterials
from share_gateway.runner import ShareStack
from share_gateway.server import (
    PendingLoginRegistry,
    UnansweredAddressWaits,
    build_gateway_app,
)
from share_gateway.testing import (
    TURN_MINT_PATH,
    FakeConnector,
    serve_connector,
    serve_wsgi,
    turn_minted_answer,
)
from share_gateway.turn import MINT_TIMEOUT_SECONDS, TurnCredentialCache

_WORKSPACE_DOMAIN = "abc.def.us1.example.com"
_RELAY_CERT = "-----BEGIN CERTIFICATE-----\nrelay\n-----END CERTIFICATE-----\n"


def test_the_query_the_screen_service_sends_is_the_one_the_gateway_mints_for() -> None:
    assert SHARE_GATEWAY_RELAY_QUERY == f"{RELAY_QUERY_PARAMETER}=1"


def test_the_limits_of_a_mint_together_stay_under_the_time_the_screen_service_waits_for_relay_servers() -> (
    None
):
    assert (
        MINT_TIMEOUT_SECONDS
        < ICE_SERVERS_TIMEOUT_SECONDS
        <= ICE_SERVERS_DEADLINE_SECONDS
    )
    # The candidates answer never waits on a mint, so its bound stays the short one.
    assert BROKER_TIMEOUT_SECONDS < MINT_TIMEOUT_SECONDS


def test_the_screen_broker_gets_candidates_without_a_mint_and_relay_servers_from_one(
    tmp_path: Path,
) -> None:
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    ice_servers: list[object] = [
        {
            "urls": ["turn:turn.cloudflare.com:3478?transport=udp"],
            "username": "u",
            "credential": "c",
        }
    ]
    connector = FakeConnector(
        {TURN_MINT_PATH: [turn_minted_answer(ice_servers, expires_at.isoformat())]}
    )
    assignment = RelayAssignment(
        endpoint_by_relay_id={"relay-1": ("203.0.113.7", 7000)},
        tls_cert_pem_by_relay_id={"relay-1": _RELAY_CERT},
        poll_seconds=60,
        media_port=40123,
        published_endpoints=[],
    )

    with serve_connector(connector) as connector_url:
        materials = ShareMaterials(
            workspace_domain=_WORKSPACE_DOMAIN,
            relay_token="tok",
            connector_url=connector_url,
            broker_url=f"https://accounts.{_WORKSPACE_DOMAIN}",
            chrome_origin="",
            is_chrome_origin_refused=False,
        )
        stack = ShareStack(
            materials,
            "auth-label",
            assignment,
            TurnCredentialCache(connector_url, materials.relay_token),
        )
        gateway_app = build_gateway_app(
            materials=materials,
            grants_path=tmp_path / "share_grants.toml",
            signing_secret="signing-secret",
            jwks_cache=JwksCache(f"{materials.broker_url}/share/jwks.json"),
            jti_registry=SingleUseJtiRegistry(),
            pending_logins=PendingLoginRegistry(),
            unanswered_waits=UnansweredAddressWaits(),
            auth_label="auth-label",
            get_registered_apps=lambda: [],
            get_connect_info=stack.connect_info,
            launch_mode="",
        )
        with serve_wsgi(gateway_app, is_threaded=True) as gateway_url:
            broker = ShareGatewayBroker(url=f"{gateway_url}/connect-info")

            candidates = broker.fetch_candidates()
            assert [(candidate.host, candidate.port) for candidate in candidates] == [
                ("203.0.113.7", 40123)
            ]
            assert connector.requests == []

            relay_servers = (
                IceServer(
                    urls=("turn:turn.cloudflare.com:3478?transport=udp",),
                    username="u",
                    credential="c",
                ),
            )
            assert broker.fetch_ice_servers().ice_servers == relay_servers
            assert broker.fetch_ice_servers().ice_servers == relay_servers
    assert connector.requests == [(TURN_MINT_PATH, "Bearer tok")]
