import base64
import hashlib
import html
import inspect
import json
import re
from collections.abc import Callable
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from urllib.parse import parse_qs
from urllib.parse import urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask
from flask.testing import FlaskClient
from share_grants.grants import load_grants
from werkzeug.test import TestResponse

from share_gateway import server as server_module
from share_gateway.caddyfile import RegisteredApp
from share_gateway.caddyfile import build_label_to_name
from share_gateway.handoff import JwksCache
from share_gateway.handoff import SingleUseJtiRegistry
from share_gateway.identity import AgentIdentity
from share_gateway.identity import IDENTITY_HEADER
from share_gateway.identity import RequesterIdentity
from share_gateway.identity import render_agent_identity_header
from share_gateway.identity import render_identity_header
from share_gateway.materials import ShareMaterials
from share_gateway.request_counts import DENIED_AGENT_ACCESS_UNCONFIGURED
from share_gateway.request_counts import DENIED_AGENT_TOKEN
from share_gateway.request_counts import DENIED_FOREIGN_HOST
from share_gateway.request_counts import DENIED_GRANTS_MISCONFIGURED
from share_gateway.request_counts import DENIED_NO_GRANT
from share_gateway.request_counts import DENIED_NO_SESSION
from share_gateway.request_counts import DENIED_ORIGIN
from share_gateway.request_counts import DENIED_REGISTRY_UNAVAILABLE
from share_gateway.request_counts import METHOD_CLASS_READ
from share_gateway.request_counts import METHOD_CLASS_WEBSOCKET
from share_gateway.request_counts import METHOD_CLASS_WRITE
from share_gateway.request_counts import OUTCOME_ALLOWED
from share_gateway.request_counts import REQUESTER_KIND_AGENT
from share_gateway.request_counts import REQUESTER_KIND_NONE
from share_gateway.request_counts import REQUESTER_KIND_OWNER
from share_gateway.request_counts import REQUESTER_KIND_USER
from share_gateway.request_counts import RequestCounter
from share_gateway.server import PendingLoginRegistry
from share_gateway.server import UnansweredAddressWaits
from share_gateway.server import build_gateway_app
from share_gateway.server import forwarded_client_ip
from share_gateway.server import page_content_security_policy
from share_gateway.session_cookie import PARTITIONED_SESSION_COOKIE_NAME
from share_gateway.session_cookie import SESSION_COOKIE_NAME
from share_gateway.session_cookie import mint_session_cookie_value
from share_gateway.testing import origins_that_look_like
from share_gateway.testing import set_cookies_by_name
from share_gateway.web_client import EXPECTED_USER_ID_PARAMETER

_DOMAIN = "host-" + "a" * 32 + "." + "b" * 32 + ".us1.imbueminds.com"
_BROKER_URL = "https://accounts.example.com"
_SIGNING_SECRET = "gateway-secret-4471"
_TEST_KID = "test-kid-1"
_BROKER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

# Every origin is an unguessable ``<name>-<rand>`` label; grants stay keyed by
# name, and the gateway maps label -> name via this registry.
_AUTH_LABEL = "auth-x7k9q2w1"
_APPS = [
    RegisteredApp(
        "system_interface",
        "system_interface-shell111",
        "127.0.0.1",
        8000,
        is_grantable=False,
        program="system_interface",
        is_critical=True,
    ),
    RegisteredApp("web", "web-web111111", "127.0.0.1", 5001, is_grantable=True, program="web", is_critical=False),
    RegisteredApp("files", "files-files111", "127.0.0.1", 5002, is_grantable=True, program="", is_critical=False),
    RegisteredApp(
        "terminal", "terminal-term1111", "127.0.0.1", 7681, is_grantable=True, program="", is_critical=False
    ),
    RegisteredApp(
        "terminal-pty", "terminal-pty-pty11111", "127.0.0.1", 7683, is_grantable=False, program="", is_critical=False
    ),
    # The machine origin, as the workspace's boot registers it.
    RegisteredApp(
        "machine", "machine-mach1111", "host.docker.internal", 1990, is_grantable=False, program="", is_critical=False
    ),
]
_LABELS = build_label_to_name(_APPS)
_SHELL_HOST = f"system_interface-shell111.{_DOMAIN}"
_WEB_HOST = f"web-web111111.{_DOMAIN}"
_TERMINAL_HOST = f"terminal-term1111.{_DOMAIN}"
_FILES_HOST = f"files-files111.{_DOMAIN}"
_PTY_HOST = f"terminal-pty-pty11111.{_DOMAIN}"
_MACHINE_HOST = f"machine-mach1111.{_DOMAIN}"
_AUTH_ORIGIN = f"https://{_AUTH_LABEL}.{_DOMAIN}"
_CHROME_ORIGIN = "https://minds.imbue.com"

_GRANTS = """
[workspace]
users = ["user-erin-0001"]
emails = ["bob@example.com"]
email_domains = []

[services.web]
emails = ["carol@example.com"]
email_domains = []
"""

_BOB_USER_ID = "user-bob-4471"


class _ManualClock:
    def __init__(self) -> None:
        self.now = 5371.0

    def __call__(self) -> float:
        return self.now


class _GatewayHarness:
    def __init__(
        self,
        app: Flask,
        client: FlaskClient,
        grants_path: Path,
        pending_logins: PendingLoginRegistry,
        clock: _ManualClock,
    ) -> None:
        self.app = app
        self.client = client
        self.grants_path = grants_path
        self.pending_logins = pending_logins
        self.clock = clock


def _make_harness(
    tmp_path: Path,
    grants_text: str = _GRANTS,
    chrome_origin: str = _CHROME_ORIGIN,
    request_counter: RequestCounter | None = None,
    admit_agent: Callable[[str, str | None], AgentIdentity | None] | None = None,
    get_registered_apps: Callable[[], Sequence[RegisteredApp] | None] = lambda: _APPS,
    launch_mode: str = "IMBUE_CLOUD",
) -> _GatewayHarness:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(grants_text)
    materials = ShareMaterials(
        workspace_domain=_DOMAIN,
        relay_token="tok",
        connector_url="https://connector.example.com",
        broker_url=_BROKER_URL,
        chrome_origin=chrome_origin,
        is_chrome_origin_refused=False,
    )
    pending_logins = PendingLoginRegistry()
    clock = _ManualClock()
    app = build_gateway_app(
        materials=materials,
        grants_path=grants_path,
        signing_secret=_SIGNING_SECRET,
        jwks_cache=JwksCache(
            f"{_BROKER_URL}/share/jwks.json",
            preloaded_keys_by_kid={_TEST_KID: _BROKER_KEY.public_key()},
        ),
        jti_registry=SingleUseJtiRegistry(),
        pending_logins=pending_logins,
        unanswered_waits=UnansweredAddressWaits(clock=clock),
        auth_label=_AUTH_LABEL,
        get_registered_apps=get_registered_apps,
        get_connect_info=lambda is_relay: {"ice_servers": [], "candidates": []},
        launch_mode=launch_mode,
        admit_agent=admit_agent,
        request_counter=request_counter,
    )
    return _GatewayHarness(app, app.test_client(), grants_path, pending_logins, clock)


def _cookie_value(set_cookie_header: str) -> str:
    return set_cookie_header.split("=", 1)[1].split(";", 1)[0]


def _session_cookie_for(email: str, is_owner: bool = False, user_id: str = _BOB_USER_ID) -> str:
    identity = RequesterIdentity(user_id=user_id, email=email, is_owner=is_owner)
    return mint_session_cookie_value(_SIGNING_SECRET, identity, _DOMAIN)


def _identity_header(response: TestResponse) -> dict[str, object]:
    return json.loads(response.headers[IDENTITY_HEADER])


def _install_session(client: FlaskClient, email: str, extra_cookies: dict[str, str] | None = None) -> None:
    # The werkzeug test client ignores a hand-written Cookie header; go
    # through its cookie jar instead.
    client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for(email))
    for name, value in (extra_cookies or {}).items():
        client.set_cookie(name, value)


def _verify_headers(
    host: str = _SHELL_HOST,
    method: str = "GET",
    uri: str = "/some/page",
    accept: str = "text/html,application/xhtml+xml",
    origin: str | None = None,
    is_websocket: bool = False,
) -> dict[str, str]:
    headers = {
        "X-Forwarded-Host": host,
        "X-Forwarded-Method": method,
        "X-Forwarded-Uri": uri,
        "Accept": accept,
    }
    if origin is not None:
        headers["Origin"] = origin
    if is_websocket:
        headers["X-Forwarded-Upgrade"] = "websocket"
    return headers


def _mint_handoff(
    nonce: str,
    email: str = "bob@example.com",
    audience: str = _DOMAIN,
    jti: str = "jti-1",
    is_owner: bool = False,
    user_id: str = _BOB_USER_ID,
    display_name: str | None = None,
    avatar_url: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "sub": user_id,
        "email": email,
        "owner": is_owner,
        "aud": audience,
        "jti": jti,
        "nonce": nonce,
        "iat": now,
        "exp": now + timedelta(seconds=60),
    }
    if display_name is not None:
        payload["display_name"] = display_name
    if avatar_url is not None:
        payload["avatar_url"] = avatar_url
    return jwt.encode(payload, _BROKER_KEY, algorithm="RS256", headers={"kid": _TEST_KID})


def test_forwarded_client_ip_takes_the_first_forwarded_entry() -> None:
    assert forwarded_client_ip({"X-Forwarded-For": "203.0.113.9, 127.0.0.1"}) == "203.0.113.9"
    assert forwarded_client_ip({"X-Forwarded-For": "2001:db8::7"}) == "2001:db8::7"
    assert forwarded_client_ip({}) == ""


def test_unauthenticated_html_navigation_redirects_to_broker_with_callback_origin(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST, uri="/x?y=1"))

    assert resp.status_code == 302
    location = resp.headers["Location"]
    assert location.startswith(f"{_BROKER_URL}/share/authorize?")
    query = parse_qs(urlsplit(location).query)
    assert query["machine_domain"] == [_DOMAIN]
    assert query["next"] == [f"https://{_WEB_HOST}/x?y=1"]
    # The callback must land on the dedicated auth origin, not the service origin.
    assert query["callback_origin"] == [_AUTH_ORIGIN]
    assert query["state"][0]
    assert "confirmed" not in query


_ERIN_USER_ID = "user-erin-0001"


def _naming(uri: str, user_id: str) -> str:
    separator = "&" if "?" in uri else "?"
    return f"{uri}{separator}{EXPECTED_USER_ID_PARAMETER}={user_id}"


@pytest.mark.parametrize(
    ("named_uri", "uri_without_name"),
    [
        (_naming("/x", _ERIN_USER_ID), "/x"),
        (_naming("/x?solo=w%2F1", _ERIN_USER_ID), "/x?solo=w%2F1"),
        (f"/x?{EXPECTED_USER_ID_PARAMETER}={_ERIN_USER_ID}&solo=w%2F1&reopened=1", "/x?solo=w%2F1&reopened=1"),
    ],
)
def test_a_page_load_naming_another_account_is_signed_in_again_as_that_account(
    tmp_path: Path, named_uri: str, uri_without_name: str
) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST, uri=named_uri))

    assert resp.status_code == 302
    assert resp.headers["Location"].startswith(f"{_BROKER_URL}/share/authorize?")
    query = _broker_query(resp)
    assert query["expected_user_id"] == [_ERIN_USER_ID]
    # The page comes back to the address it asked for, with the name gone, so the sign-in cannot repeat.
    assert query["next"] == [f"https://{_WEB_HOST}{uri_without_name}"]
    assert "confirmed" not in query


def test_a_page_load_naming_an_account_with_no_session_carries_the_name_to_the_broker(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_WEB_HOST, uri=_naming("/x", _ERIN_USER_ID))
    )

    assert resp.status_code == 302
    query = _broker_query(resp)
    assert query["expected_user_id"] == [_ERIN_USER_ID]
    assert query["next"] == [f"https://{_WEB_HOST}/x"]


def test_a_page_load_naming_the_sessions_own_account_is_sent_on_without_the_name(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_WEB_HOST, uri=_naming("/x?solo=w%2F1", _BOB_USER_ID))
    )

    assert resp.status_code == 302
    assert resp.headers["Location"] == f"https://{_WEB_HOST}/x?solo=w%2F1"


def test_a_page_load_naming_its_own_account_admits_nothing_the_session_does_not(tmp_path: Path) -> None:
    # Carol's only grant is on the web app: the name sends her on, and the address she lands on still refuses her.
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("carol@example.com", user_id="user-carol-1"))

    named = harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_TERMINAL_HOST, uri=_naming("/", "user-carol-1"))
    )
    landed = harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_TERMINAL_HOST, uri=urlsplit(named.headers["Location"]).path)
    )

    assert named.status_code == 302
    assert landed.status_code == 403


def test_a_request_that_is_no_page_load_is_verified_as_if_it_named_no_account(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, uri=_naming("/api/x", _ERIN_USER_ID), accept="application/json"),
    )

    assert resp.status_code == 200
    assert _identity_header(resp)["user_id"] == _BOB_USER_ID


def test_unauthenticated_non_html_request_gets_401(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(accept="application/json"))

    assert resp.status_code == 401


def test_unknown_label_says_nothing_is_shared_there_rather_than_refusing_the_account(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(host=f"unknown-00000000.{_DOMAIN}"))

    assert resp.status_code == 403
    page = resp.get_data(as_text=True)
    assert _heading_and_sentence(page) == ("Nothing shared here", "Check the link with the person who sent it.")
    assert "your account" not in page


def test_a_visitor_refused_by_the_grants_is_told_so_and_offered_another_account(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, '"carol"<b>@example.com')

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(uri="/desk?view=2"))

    assert resp.status_code == 403
    page = resp.get_data(as_text=True)
    # The page names the refused account, so the visitor knows which one to switch away from.
    assert _heading_and_sentence(page) == (
        "Not shared with you",
        'You\'re signed in as "carol"<b>@example.com. '
        "Ask the person who shared this page to give you access, then reload it.",
    )
    assert "<b>" not in page
    # The page is served at the address the visitor was opening, so an empty href reloads it.
    assert _buttons(page) == {"Reload": ""}
    assert _switch_account_form(page) == (
        f"{_AUTH_ORIGIN}/_auth/switch-account",
        f"https://{_SHELL_HOST}/desk?view=2",
    )
    # The form posts across origins, and caddy's "Referrer-Policy: same-origin" would make the browser send that post
    # with "Origin: null", which switch-account refuses; the page sets a policy that keeps the real Origin.
    referrer_policies = re.findall(r'<meta name="referrer" content="([^"]*)">', page)
    assert len(referrer_policies) == 1
    assert referrer_policies[0] not in ("same-origin", "no-referrer")


def test_switching_account_ends_the_session_and_asks_the_broker_which_account_to_use(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "carol@example.com")
    refused = harness.client.get("/_auth/verify", headers=_verify_headers(uri="/desk"))
    action, next_url = _switch_account_form(refused.get_data(as_text=True))

    resp = harness.client.post(
        action.removeprefix(_AUTH_ORIGIN), data={"next": next_url}, headers={"Origin": f"https://{_SHELL_HOST}"}
    )

    assert resp.status_code == 303
    query = _broker_query(resp)
    assert query["next"] == [f"https://{_SHELL_HOST}/desk"]
    assert "confirmed" not in query
    # Even where the broker remembers this visitor's account, it shows the choice rather than signing them back in.
    assert query["prompt"] == ["select_account"]
    nonce = harness.pending_logins.mint(is_retry=False)
    signed_in = harness.client.get(f"/_auth/callback?token={_mint_handoff(nonce)}&state={nonce}")
    set_by_sign_in = set_cookies_by_name(signed_in)
    cleared = set_cookies_by_name(resp)
    assert set(cleared) == set(set_by_sign_in) == {SESSION_COOKIE_NAME, PARTITIONED_SESSION_COOKIE_NAME}
    for name, header in cleared.items():
        assert _cookie_value(header) == ""
        assert "Max-Age=0" in header
        assert _cookie_attributes(header) == _cookie_attributes(set_by_sign_in[name])


def test_switching_account_drops_a_foreign_next(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.post(
        "/_auth/switch-account", data={"next": "https://evil.example.com/"}, headers={"Origin": f"https://{_WEB_HOST}"}
    )

    assert resp.status_code == 303
    assert _broker_query(resp)["next"] == [""]


def test_a_link_to_switch_account_never_signs_the_visitor_out(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "carol@example.com")

    resp = harness.client.get(f"/_auth/switch-account?next=https://{_SHELL_HOST}/desk")

    assert resp.status_code == 405
    assert set_cookies_by_name(resp) == {}


@pytest.mark.parametrize("origin", ["https://evil.example.com", None], ids=["foreign-origin", "no-origin"])
def test_a_switch_posted_from_another_site_is_refused_and_keeps_the_session(
    tmp_path: Path, origin: str | None
) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "carol@example.com")

    resp = harness.client.post(
        "/_auth/switch-account",
        data={"next": f"https://{_SHELL_HOST}/desk"},
        headers={} if origin is None else {"Origin": origin},
    )

    assert resp.status_code == 403
    assert set_cookies_by_name(resp) == {}
    page = resp.get_data(as_text=True)
    assert "<h1>This page can't be opened from another site</h1>" in page
    assert _buttons(page) == {"Open this page": f"https://{_SHELL_HOST}/desk"}


def test_workspace_grant_allows_shell_and_services_and_strips_cookie(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com", extra_cookies={"other": "1"})

    shell = harness.client.get("/_auth/verify", headers=_verify_headers())
    service = harness.client.get("/_auth/verify", headers=_verify_headers(host=_TERMINAL_HOST))

    assert shell.status_code == 200
    assert shell.headers["X-Share-Filtered-Cookie"] == "other=1"
    assert service.status_code == 200


def test_per_service_grant_scopes_to_that_service_only(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "carol@example.com")

    allowed = harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST))
    shell = harness.client.get("/_auth/verify", headers=_verify_headers())
    sibling = harness.client.get("/_auth/verify", headers=_verify_headers(host=_FILES_HOST))

    assert allowed.status_code == 200
    assert shell.status_code == 403
    assert sibling.status_code == 403


def test_a_per_service_grant_on_a_system_app_admits_to_it(tmp_path: Path) -> None:
    grants_text = _GRANTS + '\n[services.terminal]\nemails = ["dan@example.com"]\nemail_domains = []\n'
    harness = _make_harness(tmp_path, grants_text=grants_text)
    _install_session(harness.client, "dan@example.com")

    terminal = harness.client.get("/_auth/verify", headers=_verify_headers(host=_TERMINAL_HOST))
    shell = harness.client.get("/_auth/verify", headers=_verify_headers())

    assert terminal.status_code == 200
    assert shell.status_code == 403


def test_a_per_service_grant_on_an_internal_app_admits_only_through_the_workspace(tmp_path: Path) -> None:
    grants_text = _GRANTS + '\n[services.terminal-pty]\nemails = ["dan@example.com"]\nemail_domains = []\n'
    harness = _make_harness(tmp_path, grants_text=grants_text)

    _install_session(harness.client, "dan@example.com")
    per_app_visitor = harness.client.get("/_auth/verify", headers=_verify_headers(host=_PTY_HOST))
    _install_session(harness.client, "bob@example.com")
    workspace_visitor = harness.client.get("/_auth/verify", headers=_verify_headers(host=_PTY_HOST))

    assert per_app_visitor.status_code == 403
    assert workspace_visitor.status_code == 200


def test_callback_refuses_a_visitor_whose_only_grant_is_on_an_internal_app(tmp_path: Path) -> None:
    grants_text = (
        "[workspace]\nemails = []\nemail_domains = []\n\n"
        '[services.terminal-pty]\nemails = ["dan@example.com"]\nemail_domains = []\n\n'
        '[services.terminal]\nemails = ["erin@example.com"]\nemail_domains = []\n'
    )
    harness = _make_harness(tmp_path, grants_text=grants_text)

    pty_nonce = harness.pending_logins.mint(is_retry=False)
    pty_only = harness.client.get(
        f"/_auth/callback?token={_mint_handoff(pty_nonce, email='dan@example.com', jti='jti-dan')}&state={pty_nonce}"
    )
    terminal_nonce = harness.pending_logins.mint(is_retry=False)
    terminal_only = harness.client.get(
        f"/_auth/callback?token={_mint_handoff(terminal_nonce, email='erin@example.com', jti='jti-erin')}"
        f"&state={terminal_nonce}"
    )

    assert pty_only.status_code == 403
    assert terminal_only.status_code == 302


def test_revocation_is_instant_via_grants_file(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")
    assert harness.client.get("/_auth/verify", headers=_verify_headers()).status_code == 200

    harness.grants_path.write_text("[workspace]\nemails = []\nemail_domains = []\n")

    assert harness.client.get("/_auth/verify", headers=_verify_headers()).status_code == 403


def test_malformed_grants_fail_closed_with_the_misconfigured_page(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, grants_text="not toml [[")
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_auth/verify", headers=_verify_headers())

    # A visitor is kept out, but told the owner has to fix sharing rather than
    # that they were never granted access.
    assert resp.status_code == 503
    assert _heading_and_sentence(resp.get_data(as_text=True)) == (
        "Sharing is misconfigured",
        "Nobody can be let in right now. The workspace owner needs to fix the workspace's sharing settings.",
    )


def test_malformed_grants_never_block_the_owner(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, grants_text="not toml [[")
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True))

    resp = harness.client.get("/_auth/verify", headers=_verify_headers())

    assert resp.status_code == 200


def test_websocket_upgrade_requires_workspace_origin_even_with_session(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    no_origin = harness.client.get("/_auth/verify", headers=_verify_headers(is_websocket=True))
    foreign = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(is_websocket=True, origin="https://evil.example.com"),
    )
    ours = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, is_websocket=True, origin=f"https://{_WEB_HOST}"),
    )

    assert no_origin.status_code == 403
    assert foreign.status_code == 403
    assert ours.status_code == 200


def test_post_with_foreign_origin_is_rejected(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(method="POST", origin="https://evil.example.com"),
    )

    assert resp.status_code == 403
    page = resp.get_data(as_text=True)
    assert _heading_and_sentence(page) == (
        "This page can't be opened from another site",
        "This is for your security. Open the page directly instead.",
    )
    assert "your account" not in page
    # Served at the address the request was for, so an empty href opens that page with a plain GET.
    assert _buttons(page) == {"Open this page": ""}


def test_callback_sets_both_domain_cookies_and_redirects_to_next(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce)

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}&next=https://{_WEB_HOST}/panel")

    assert resp.status_code == 302
    assert resp.headers["Location"] == f"https://{_WEB_HOST}/panel"
    set_cookies = set_cookies_by_name(resp)
    assert set(set_cookies) == {SESSION_COOKIE_NAME, PARTITIONED_SESSION_COOKIE_NAME}
    for header in set_cookies.values():
        assert f"Domain={_DOMAIN}" in header
        assert "HttpOnly" in header
        assert "Secure" in header
    # The plain copy is the one a top-level (phone) visit keeps, and Lax keeps
    # it off a foreign site's subresource requests; only the cross-site iframe
    # copy is SameSite=None and carries Partitioned.
    assert "SameSite=Lax" in set_cookies[SESSION_COOKIE_NAME]
    assert "Partitioned" not in set_cookies[SESSION_COOKIE_NAME]
    assert "SameSite=None" in set_cookies[PARTITIONED_SESSION_COOKIE_NAME]
    assert "Partitioned" in set_cookies[PARTITIONED_SESSION_COOKIE_NAME]

    plain_value = _cookie_value(set_cookies[SESSION_COOKIE_NAME])
    assert plain_value == _cookie_value(set_cookies[PARTITIONED_SESSION_COOKIE_NAME])
    harness.client.set_cookie(SESSION_COOKIE_NAME, plain_value)
    verified = harness.client.get("/_auth/verify", headers=_verify_headers())
    assert verified.status_code == 200


def test_verify_accepts_the_partitioned_copy_alone(tmp_path: Path) -> None:
    # A browser inside the hosted chrome's iframe sends only the partitioned
    # copy; it must open the session just like the plain one.
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(PARTITIONED_SESSION_COOKIE_NAME, _session_cookie_for("bob@example.com"))
    verified = harness.client.get("/_auth/verify", headers=_verify_headers())
    assert verified.status_code == 200
    assert verified.headers["X-Share-Filtered-Cookie"] == ""


def test_callback_clamps_foreign_next_to_the_shell_label(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce)

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}&next=https://evil.example.com/")

    assert resp.status_code == 302
    # The bare domain no longer routes, so a foreign next falls back to the
    # shell (system_interface) label origin.
    assert resp.headers["Location"] == f"https://{_SHELL_HOST}/"


def _cookie_attributes(set_cookie_header: str) -> set[str]:
    """The attributes that identify which stored cookie a Set-Cookie replaces."""
    attributes = {part.strip() for part in set_cookie_header.split(";")[1:]}
    return {attribute for attribute in attributes if not attribute.startswith(("Max-Age=", "Expires="))}


def _text(markup: str) -> str:
    """What a reader sees of ``markup``: its tags dropped, its entities read, its whitespace collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def _heading_and_sentence(page: str) -> tuple[str, str]:
    """A gateway page's heading and the paragraph under it, as a reader sees them."""
    heading = re.search(r"<h1>(.*?)</h1>", page, re.DOTALL)
    paragraph = re.search(r"<p>(.*?)</p>", page, re.DOTALL)
    assert heading is not None and paragraph is not None, page
    return _text(heading.group(1)), _text(paragraph.group(1))


def _sentence_less_heading(page: str) -> str:
    """The heading of a gateway page that says nothing under it."""
    heading = re.search(r"<h1>(.*?)</h1>", page, re.DOTALL)
    assert heading is not None and "<p>" not in page, page
    return _text(heading.group(1))


def _buttons(page: str) -> dict[str, str]:
    """The page's buttons in order, each label to its unescaped href."""
    return {
        label: html.unescape(href)
        for href, label in re.findall(r'<a class="button(?: [^"]*)?" href="([^"]*)">([^<]*)</a>', page)
    }


def _switch_account_form(page: str) -> tuple[str, str]:
    """The switch-account form's unescaped action and the ``next`` it posts."""
    match = re.search(
        r'<form method="post" action="([^"]*)"><input type="hidden" name="next" value="([^"]*)">'
        r'<button class="button secondary" type="submit">Sign in with a different account</button></form>',
        page,
    )
    assert match is not None
    return html.unescape(match.group(1)), html.unescape(match.group(2))


def _broker_query(response: TestResponse) -> dict[str, list[str]]:
    location = response.headers["Location"]
    assert location.startswith(f"{_BROKER_URL}/share/authorize?")
    return parse_qs(location.removeprefix(f"{_BROKER_URL}/share/authorize?"), keep_blank_values=True)


def test_callback_with_an_unknown_nonce_and_no_session_retries_through_the_broker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get(
        f"/_auth/callback?token=secret-token-4471&state=never-minted&next=https://{_WEB_HOST}/panel"
    )

    # Not a dead end: one more (confirmed) trip through the broker, keeping the
    # visitor's destination, on a nonce the registry knows is the retry.
    assert resp.status_code == 302
    query = _broker_query(resp)
    assert query["next"] == [f"https://{_WEB_HOST}/panel"]
    assert query["confirmed"] == ["1"]
    assert "prompt" not in query
    retry = harness.pending_logins.consume(query["state"][0])
    assert retry is not None
    assert retry.is_retry is True
    # The denial is logged with its reason, and the token never reaches the log.
    logged = capsys.readouterr().err
    assert "Denied" in logged
    assert "nonce is unknown" in logged
    assert "secret-token-4471" not in logged


def test_callback_with_an_unknown_nonce_drops_a_foreign_next_before_retrying(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get("/_auth/callback?token=whatever&state=never-minted&next=https://evil.example.com/")

    assert resp.status_code == 302
    assert _broker_query(resp)["next"] == [""]


def test_callback_replayed_by_a_signed_in_visitor_just_lands_them_on_next(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce)
    first = harness.client.get(f"/_auth/callback?token={token}&state={nonce}&next=https://{_WEB_HOST}/panel")
    assert first.status_code == 302
    harness.client.set_cookie(SESSION_COOKIE_NAME, _cookie_value(set_cookies_by_name(first)[SESSION_COOKIE_NAME]))

    # The back button (or a reopened tab) replays the consumed callback URL.
    replay = harness.client.get(f"/_auth/callback?token={token}&state={nonce}&next=https://{_WEB_HOST}/panel")

    assert replay.status_code == 302
    assert replay.headers["Location"] == f"https://{_WEB_HOST}/panel"
    assert "Set-Cookie" not in replay.headers


def test_callback_replayed_with_a_session_clamps_a_foreign_next_to_the_shell(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    replay = harness.client.get("/_auth/callback?token=whatever&state=never-minted&next=https://evil.example.com/")

    assert replay.status_code == 302
    assert replay.headers["Location"] == f"https://{_SHELL_HOST}/"


def test_callback_retry_that_fails_again_shows_the_expired_link_page(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    first = harness.client.get("/_auth/callback?token=whatever&state=never-minted")
    retry_nonce = _broker_query(first)["state"][0]

    # The broker comes back on the retry nonce with a token that does not
    # verify (here: minted for another nonce). No third trip -- a dead end
    # that tells the visitor what to do.
    mismatched = _mint_handoff("some-other-nonce", jti="jti-retry")
    resp = harness.client.get(f"/_auth/callback?token={mismatched}&state={retry_nonce}")

    assert resp.status_code == 403
    assert _heading_and_sentence(resp.get_data(as_text=True)) == (
        "Sign-in link expired",
        "It may already have been used. Open the workspace link again.",
    )
    # The retry nonce was single-use like any other.
    assert harness.pending_logins.consume(retry_nonce) is None


def test_callback_retry_with_a_good_token_signs_the_visitor_in(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    first = harness.client.get(f"/_auth/callback?token=whatever&state=never-minted&next=https://{_WEB_HOST}/panel")
    retry_query = _broker_query(first)
    retry_nonce = retry_query["state"][0]
    token = _mint_handoff(retry_nonce, jti="jti-retry-ok")

    resp = harness.client.get(f"/_auth/callback?token={token}&state={retry_nonce}&next={retry_query['next'][0]}")

    assert resp.status_code == 302
    assert resp.headers["Location"] == f"https://{_WEB_HOST}/panel"
    assert set(set_cookies_by_name(resp)) == {SESSION_COOKIE_NAME, PARTITIONED_SESSION_COOKIE_NAME}


def test_callback_without_a_token_heals_like_a_bad_one(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    nonce = harness.pending_logins.mint(is_retry=False)

    resp = harness.client.get(f"/_auth/callback?state={nonce}")

    assert resp.status_code == 302
    assert _broker_query(resp)["confirmed"] == ["1"]
    # The nonce was still consumed on the way.
    assert harness.pending_logins.consume(nonce) is None


def test_callback_heals_wrong_audience_and_nonce_mismatch_but_refuses_a_stranger(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    nonce_one = harness.pending_logins.mint(is_retry=False)
    wrong_audience = _mint_handoff(nonce_one, audience="other.example.com", jti="jti-aud")
    assert harness.client.get(f"/_auth/callback?token={wrong_audience}&state={nonce_one}").status_code == 302

    nonce_two = harness.pending_logins.mint(is_retry=False)
    mismatched = _mint_handoff("some-other-nonce", jti="jti-nonce")
    assert harness.client.get(f"/_auth/callback?token={mismatched}&state={nonce_two}").status_code == 302

    # A verified visitor with no grant is the one case that is a plain refusal.
    nonce_three = harness.pending_logins.mint(is_retry=False)
    stranger = _mint_handoff(nonce_three, email="stranger@nowhere.dev", jti="jti-stranger")
    refused = harness.client.get(
        f"/_auth/callback?token={stranger}&state={nonce_three}&next=https://{_WEB_HOST}/panel"
    )
    assert refused.status_code == 403
    page = refused.get_data(as_text=True)
    assert _heading_and_sentence(page)[1].startswith("You're signed in as stranger@nowhere.dev. ")
    assert _switch_account_form(page)[1] == f"https://{_WEB_HOST}/panel"
    # Served at the spent callback address, so Reload goes to the page the visitor was opening.
    assert _buttons(page)["Reload"] == f"https://{_WEB_HOST}/panel"


def test_callback_with_a_missing_grants_file_shows_the_misconfigured_page(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    harness.grants_path.unlink()
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce)

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}")

    assert resp.status_code == 503
    assert _heading_and_sentence(resp.get_data(as_text=True))[0] == "Sharing is misconfigured"
    assert "Set-Cookie" not in resp.headers


def test_loading_and_healthz_endpoints(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    assert harness.client.get("/_auth/healthz").status_code == 200
    loading = harness.client.get("/_auth/loading")
    assert loading.status_code == 503
    assert 'http-equiv="refresh"' in loading.get_data(as_text=True)
    assert 'class="spinner"' in loading.get_data(as_text=True)


def _inline_style_hash(html: str) -> str:
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    return base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode("ascii")


def test_gateway_pages_carry_a_policy_admitting_exactly_their_stylesheet(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    loading = harness.client.get("/_auth/loading")
    forbidden = harness.client.get("/_auth/verify", headers=_verify_headers(host=f"unknown-00000000.{_DOMAIN}"))

    assert forbidden.status_code == 403
    for page in (loading, forbidden):
        policy = page.headers["Content-Security-Policy"]
        assert policy == page_content_security_policy(_DOMAIN, _BROKER_URL)
        # The one form the pages carry posts to the auth origin, whose redirects go through the broker and may come
        # back through the callback to the app being opened: the workspace's own origins and the broker, nowhere else.
        assert policy.endswith(f"; form-action https://*.{_DOMAIN} {_BROKER_URL}")
        # The hash is the page's actual stylesheet, so a browser enforcing the
        # policy still renders the page as styled.
        assert f"'sha256-{_inline_style_hash(page.get_data(as_text=True))}'" in policy
        assert "default-src 'none'" in policy
        assert "'unsafe-inline'" not in policy
    assert "Content-Security-Policy" not in harness.client.get("/_health").headers


def _every_page_the_gateway_defines() -> list[str]:
    """Each page the server module defines: a rendered page, what a page function renders with placeholder text for
    each of its arguments, and both readers' versions of a page that words itself per reader."""
    pages: list[str] = []
    for name, value in vars(server_module).items():
        if isinstance(value, str) and value.startswith("<!DOCTYPE html>"):
            pages.append(value)
        elif inspect.isfunction(value) and value.__module__ == server_module.__name__ and name.endswith("_page"):
            parameters = inspect.signature(value).parameters.values()
            required = [parameter for parameter in parameters if parameter.default is inspect.Parameter.empty]
            pages.append(value(*["someone@example.com"] * len(required)))
        elif type(value).__module__ == server_module.__name__ and callable(getattr(value, "render", None)):
            pages.extend(value.render(is_member, None) for is_member in (True, False))
    return pages


def test_every_gateway_page_leads_with_one_filled_button_and_outlines_the_rest() -> None:
    given_up_with_the_workspace = [
        value.render(True, "https://workspace.example/")
        for value in vars(server_module).values()
        if type(value).__module__ == server_module.__name__ and callable(getattr(value, "render", None))
    ]
    seen: list[list[str]] = []
    for page in _every_page_the_gateway_defines() + given_up_with_the_workspace:
        tags = re.findall(r"<(?:a|button)\b([^>]*)>", page)
        classes = [css.group(1) if (css := re.search(r'class="([^"]*)"', tag)) else "" for tag in tags]
        if not classes:
            continue
        # Nothing bare: every link or button on a gateway page is drawn as a button.
        assert classes[0] == "button" and all(css == "button secondary" for css in classes[1:]), page
        seen.append(classes)

    # A page with a second button, so the scan reads the rest too.
    assert ["button", "button secondary"] in seen


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def test_no_gateway_page_opens_its_sentence_with_its_own_heading() -> None:
    headings: set[str] = set()
    for page in _every_page_the_gateway_defines():
        if "<h1>" not in page or "<p>" not in page:
            continue
        heading, sentence = _heading_and_sentence(page)
        heading_words = _words(heading)
        headings.add(" ".join(heading_words))
        assert _words(sentence)[: len(heading_words)] != heading_words, page

    # One page of each kind the scan reads (a rendered page, a page function, a page worded per reader), so the scan
    # cannot pass by finding nothing.
    assert {"sign in link expired", "not shared with you", "this app isn't responding"} <= headings


def test_verify_hands_the_owner_the_identity_record(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(
        SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True, user_id="user-owner-9c21")
    )

    resp = harness.client.get("/_auth/verify", headers=_verify_headers())

    assert resp.status_code == 200
    assert _identity_header(resp) == {"owner": True, "user_id": "user-owner-9c21", "email": "owner@example.com"}
    assert "X-Share-Owner" not in resp.headers
    assert "X-Share-Email" not in resp.headers


def test_verify_hands_a_visitor_their_record(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_auth/verify", headers=_verify_headers())

    assert resp.status_code == 200
    assert _identity_header(resp) == {"owner": False, "user_id": _BOB_USER_ID, "email": "bob@example.com"}


def test_legacy_cookie_without_a_user_id_is_treated_as_no_session(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    now = datetime.now(timezone.utc)
    legacy = jwt.encode(
        {"email": "bob@example.com", "owner": False, "aud": _DOMAIN, "iat": now, "exp": now + timedelta(hours=1)},
        _SIGNING_SECRET,
        algorithm="HS256",
    )
    harness.client.set_cookie(SESSION_COOKIE_NAME, legacy)

    navigation = harness.client.get("/_auth/verify", headers=_verify_headers())
    fetch = harness.client.get("/_auth/verify", headers=_verify_headers(accept="application/json"))

    # An HTML navigation silently re-runs the handoff; a fetch waits for it.
    assert navigation.status_code == 302
    assert navigation.headers["Location"].startswith(f"{_BROKER_URL}/share/authorize?")
    assert fetch.status_code == 401


def test_user_id_grant_admits_a_visitor_whose_email_changed(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "erin-renamed@elsewhere.dev")
    harness.client.set_cookie(
        SESSION_COOKIE_NAME, _session_cookie_for("erin-renamed@elsewhere.dev", user_id="user-erin-0001")
    )

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(host=_TERMINAL_HOST))

    assert resp.status_code == 200
    assert _identity_header(resp)["user_id"] == "user-erin-0001"


def test_verify_upgrades_an_email_invitation_to_a_user_grant(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_auth/verify", headers=_verify_headers())

    assert resp.status_code == 200
    grants = load_grants(harness.grants_path)
    assert grants.workspace.users == {_BOB_USER_ID, "user-erin-0001"}
    assert grants.workspace.emails == set()
    # The per-service invitation for someone else is untouched.
    assert grants.services["web"].emails == {"carol@example.com"}
    # The upgraded grant is what admits the visitor from now on.
    assert harness.client.get("/_auth/verify", headers=_verify_headers()).status_code == 200


def test_owner_requests_never_rewrite_the_grants_file(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(
        SESSION_COOKIE_NAME, _session_cookie_for("bob@example.com", is_owner=True, user_id="user-owner-9c21")
    )
    before = harness.grants_path.read_text()

    assert harness.client.get("/_auth/verify", headers=_verify_headers()).status_code == 200

    assert harness.grants_path.read_text() == before


def test_callback_upgrades_the_invitation_it_admitted(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce, email="carol@example.com", user_id="user-carol-7c02")

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}")

    assert resp.status_code == 302
    grants = load_grants(harness.grants_path)
    assert grants.services["web"].users == {"user-carol-7c02"}
    assert grants.services["web"].emails == set()
    assert grants.workspace.emails == {"bob@example.com"}


def test_callback_ignores_profile_claims_from_an_older_broker(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(
        nonce, display_name="Bob", avatar_url="https://accounts.example.com/users/user-bob-4471/avatar/1234"
    )

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}")

    assert resp.status_code == 302
    cookie_value = _cookie_value(set_cookies_by_name(resp)[SESSION_COOKIE_NAME])
    session_claims = jwt.decode(cookie_value, _SIGNING_SECRET, algorithms=["HS256"], audience=_DOMAIN)
    assert "display_name" not in session_claims
    assert "avatar_url" not in session_claims
    harness.client.set_cookie(SESSION_COOKIE_NAME, cookie_value)
    verified = harness.client.get("/_auth/verify", headers=_verify_headers())
    assert _identity_header(verified) == {"owner": False, "user_id": _BOB_USER_ID, "email": "bob@example.com"}


def test_callback_owner_is_admitted_without_a_grant(tmp_path: Path) -> None:
    # The owner never appears in the grants file, but the broker vouches for
    # ownership by user id, so an owner handoff is admitted regardless.
    harness = _make_harness(tmp_path, grants_text="[workspace]\nemails = []\nemail_domains = []\n")
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce, email="owner@example.com", is_owner=True)

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}&next=https://{_SHELL_HOST}/")

    assert resp.status_code == 302
    plain_header = set_cookies_by_name(resp)[SESSION_COOKIE_NAME]
    harness.client.set_cookie(SESSION_COOKIE_NAME, _cookie_value(plain_header))
    verified = harness.client.get("/_auth/verify", headers=_verify_headers())
    assert verified.status_code == 200
    assert _identity_header(verified)["owner"] is True


def test_non_owner_without_grant_is_still_rejected_at_callback(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, grants_text="[workspace]\nemails = []\nemail_domains = []\n")
    nonce = harness.pending_logins.mint(is_retry=False)
    token = _mint_handoff(nonce, email="stranger@example.com", is_owner=False)

    resp = harness.client.get(f"/_auth/callback?token={token}&state={nonce}")

    assert resp.status_code == 403


def test_health_unauthenticated_is_bare_liveness_with_cors(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get("/_health", headers={"Origin": _CHROME_ORIGIN})

    assert resp.status_code == 204
    assert resp.headers["Access-Control-Allow-Origin"] == _CHROME_ORIGIN
    assert resp.headers["Access-Control-Allow-Credentials"] == "true"


def test_health_authenticated_reports_backend_detail(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("bob@example.com", is_owner=True))

    resp = harness.client.get("/_health", headers={"Origin": _CHROME_ORIGIN})

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["gateway"] == "ok"
    assert body["backend"] == "ok"
    assert body["owner"] is True


@pytest.mark.parametrize("is_owner", [True, False])
def test_health_tells_a_session_whose_it_is(tmp_path: Path, is_owner: bool) -> None:
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(
        SESSION_COOKIE_NAME, _session_cookie_for("bob@example.com", is_owner=is_owner, user_id=_ERIN_USER_ID)
    )

    resp = harness.client.get("/_health", headers={"Origin": _CHROME_ORIGIN})

    assert resp.get_json()["user_id"] == _ERIN_USER_ID


def test_health_cors_only_echoes_the_configured_chrome_origin(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get("/_health", headers={"Origin": "https://evil.example.com"})

    assert resp.status_code == 204
    assert "Access-Control-Allow-Origin" not in resp.headers


def test_health_preflight_is_answered(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.options("/_health", headers={"Origin": _CHROME_ORIGIN})

    assert resp.status_code == 204
    assert resp.headers["Access-Control-Allow-Origin"] == _CHROME_ORIGIN
    assert "GET" in resp.headers["Access-Control-Allow-Methods"]


def test_expired_session_cookie_is_rejected(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {"email": "bob@example.com", "aud": _DOMAIN, "iat": now - timedelta(days=2), "exp": now - timedelta(days=1)},
        _SIGNING_SECRET,
        algorithm="HS256",
    )

    harness.client.set_cookie(SESSION_COOKIE_NAME, expired)

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(accept="application/json"))

    assert resp.status_code == 401


def test_health_owner_detail_includes_the_service_label_map(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True))

    resp = harness.client.get("/_health", headers={"Origin": _CHROME_ORIGIN})

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["owner"] is True
    assert body["services"] == {name: label for label, name in _LABELS.items()}
    assert body["auth_label"] == _AUTH_LABEL


def test_health_visitor_detail_omits_the_service_label_map(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_health")

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["owner"] is False
    assert "services" not in body
    assert "auth_label" not in body


def test_post_with_the_chrome_origin_is_allowed(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True))

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, method="POST", origin=_CHROME_ORIGIN),
    )

    assert resp.status_code == 200


def test_post_with_the_chrome_origin_is_rejected_when_no_chrome_is_configured(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, chrome_origin="")
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True))

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, method="POST", origin=_CHROME_ORIGIN),
    )

    assert resp.status_code == 403


def test_chrome_preflight_passes_verify_without_a_session(tmp_path: Path) -> None:
    # Preflights never carry credentials, so the forward_auth must let the
    # chrome's OPTIONS through for the service to answer with CORS headers.
    harness = _make_harness(tmp_path)

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, method="OPTIONS", origin=_CHROME_ORIGIN, accept="*/*"),
    )

    assert resp.status_code == 200


def test_foreign_preflight_still_requires_a_session(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, method="OPTIONS", origin="https://evil.example.com", accept="*/*"),
    )

    assert resp.status_code == 401


def _unresponsive_page(harness: _GatewayHarness, host: str) -> str:
    resp = harness.client.get("/_auth/unresponsive", headers={"Host": host})
    assert resp.status_code == 503
    return resp.get_data(as_text=True)


# The headings of the not-responding page while it waits, and once it has given up.
_WAITING = "Waiting for this page"
_GAVE_UP = "This page isn't responding"


def _wait_out_a_minute(harness: _GatewayHarness, host: str) -> str:
    """Reload the not-responding page every three seconds for a minute; answers the last page."""
    page = _unresponsive_page(harness, host)
    for _reload in range(20):
        harness.clock.now += 3.0
        page = _unresponsive_page(harness, host)
    return page


def test_an_app_that_stops_answering_is_waited_on_then_reported_as_not_responding(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    first = _unresponsive_page(harness, _WEB_HOST)
    last = _wait_out_a_minute(harness, _WEB_HOST)

    assert _heading_and_sentence(first) == (_WAITING, "It will open as soon as it answers.")
    assert 'http-equiv="refresh"' in first
    assert 'class="spinner"' in first
    assert _heading_and_sentence(last) == (_GAVE_UP, "Let the person who shared it know.")
    assert 'http-equiv="refresh"' not in last
    assert 'class="spinner"' not in last
    assert ">Try again</a>" in last


def test_an_app_the_workspace_never_restarts_on_its_own_says_the_owner_may_need_to_restart_it(
    tmp_path: Path,
) -> None:
    harness = _make_harness(tmp_path)

    last = _wait_out_a_minute(harness, _FILES_HOST)

    assert _heading_and_sentence(last) == (
        "This app isn't responding",
        "The workspace owner may need to restart it.",
    )
    assert ">Try again</a>" in last


def test_the_wait_starts_over_once_the_address_has_gone_quiet(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    assert _heading_and_sentence(_wait_out_a_minute(harness, _WEB_HOST))[0] == _GAVE_UP

    # A press of Try again soon after is still the same outage.
    harness.clock.now += 10.0
    assert _heading_and_sentence(_unresponsive_page(harness, _WEB_HOST))[0] == _GAVE_UP

    # Long enough without a request that the app may have answered in between: a fresh wait.
    harness.clock.now += 45.0
    assert _heading_and_sentence(_unresponsive_page(harness, _WEB_HOST))[0] == _WAITING


def test_one_address_spelled_differently_is_one_wait(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _unresponsive_page(harness, f"{_WEB_HOST.upper()}:443")

    last = _wait_out_a_minute(harness, _WEB_HOST)

    assert _heading_and_sentence(last)[0] == _GAVE_UP
    assert _heading_and_sentence(_unresponsive_page(harness, f"{_WEB_HOST.upper()}:443"))[0] == _GAVE_UP


@pytest.mark.parametrize("method", ["POST", "MOVE", "MKCOL"])
def test_a_page_request_of_any_method_to_an_app_that_stops_answering_is_part_of_the_same_wait(
    tmp_path: Path, method: str
) -> None:
    harness = _make_harness(tmp_path)
    _unresponsive_page(harness, _WEB_HOST)
    for _reload in range(19):
        harness.clock.now += 3.0
        _unresponsive_page(harness, _WEB_HOST)

    harness.clock.now += 3.0
    posted = harness.client.open("/_auth/unresponsive", method=method, headers={"Host": _WEB_HOST})

    assert posted.status_code == 503
    assert _heading_and_sentence(posted.get_data(as_text=True))[0] == _GAVE_UP


def test_each_address_waits_on_its_own(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _wait_out_a_minute(harness, _WEB_HOST)

    assert _heading_and_sentence(_unresponsive_page(harness, _TERMINAL_HOST))[0] == _WAITING


def test_connect_info_asks_the_stack_for_relay_servers_only_with_the_relay_query_and_forbids_caching(
    tmp_path: Path,
) -> None:
    grants_path = tmp_path / "share_grants.toml"
    grants_path.write_text(_GRANTS)
    materials = ShareMaterials(
        workspace_domain=_DOMAIN,
        relay_token="tok",
        connector_url="https://connector.example.com",
        broker_url=_BROKER_URL,
        chrome_origin=_CHROME_ORIGIN,
        is_chrome_origin_refused=False,
    )
    candidates = [
        {
            "host": "relay-us1.example",
            "port": 40123,
            "protocol": "tcp",
            "guest_port": 59000,
        }
    ]
    direct_answer: dict[str, object] = {"ice_servers": [], "candidates": candidates}
    relay_answer: dict[str, object] = {
        "ice_servers": [
            {
                "urls": ["turn:t:3478?transport=udp"],
                "username": "u",
                "credential": "c",
            }
        ],
        "candidates": candidates,
    }
    relay_flags_asked: list[bool] = []

    def get_connect_info(is_relay: bool) -> dict[str, object]:
        relay_flags_asked.append(is_relay)
        return relay_answer if is_relay else direct_answer

    app = build_gateway_app(
        materials=materials,
        grants_path=grants_path,
        signing_secret=_SIGNING_SECRET,
        jwks_cache=JwksCache("https://accounts.example.com/share/jwks.json"),
        jti_registry=SingleUseJtiRegistry(),
        pending_logins=PendingLoginRegistry(),
        unanswered_waits=UnansweredAddressWaits(),
        auth_label=_AUTH_LABEL,
        get_registered_apps=lambda: _APPS,
        get_connect_info=get_connect_info,
        launch_mode="IMBUE_CLOUD",
    )
    client = app.test_client()
    direct = client.get("/connect-info")
    assert direct.status_code == 200
    assert direct.get_json() == direct_answer
    assert direct.headers["Cache-Control"] == "no-store"
    # Only the exact flag the Screen service sends asks for relay servers.
    assert client.get("/connect-info?relay=0").get_json() == direct_answer
    assert client.get("/connect-info?relay=true").get_json() == direct_answer
    relay = client.get("/connect-info?relay=1")
    assert relay.get_json() == relay_answer
    assert relay.headers["Cache-Control"] == "no-store"
    assert relay_flags_asked == [False, False, False, True]


def _counted_keys(counter: RequestCounter) -> list[tuple[str, str, str, str, str, int]]:
    return [
        (
            str(r["service"]),
            str(r["requester_kind"]),
            str(r["requester_id"]),
            str(r["method_class"]),
            str(r["outcome"]),
            int(str(r["request_count"])),
        )
        for r in counter.drain(is_final=True)
    ]


def test_verify_counts_every_answer_by_service_requester_method_and_outcome(tmp_path: Path) -> None:
    counter = RequestCounter(tmp_path / "events.jsonl")
    harness = _make_harness(tmp_path, request_counter=counter)

    # No session: an HTML navigation is bounced to the broker, a fetch gets 401; both are the same refusal.
    harness.client.get("/_auth/verify", headers=_verify_headers())
    harness.client.get("/_auth/verify", headers=_verify_headers(accept="application/json"))
    # A hostname that is not the workspace's, and a POST from a foreign Origin.
    harness.client.get("/_auth/verify", headers=_verify_headers(host="stranger.example.com"))
    harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_WEB_HOST, method="POST", origin="https://evil.example")
    )
    # The hosted chrome's preflight passes through, counted as nobody's.
    harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_WEB_HOST, method="OPTIONS", origin=_CHROME_ORIGIN)
    )
    # A visitor on the workspace grant reads twice and opens a WebSocket; one on no grant is refused.
    _install_session(harness.client, "bob@example.com")
    harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST))
    harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST))
    harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_WEB_HOST, is_websocket=True, origin=f"https://{_WEB_HOST}"),
    )
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("eve@example.com", user_id="user-eve-9"))
    harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST))
    # The owner writes, with no id of their own in the record.
    harness.client.set_cookie(
        SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True, user_id="user-owner-1")
    )
    harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_FILES_HOST, method="PUT", origin=f"https://{_FILES_HOST}")
    )

    assert sorted(_counted_keys(counter)) == sorted(
        [
            ("system_interface", REQUESTER_KIND_NONE, "", METHOD_CLASS_READ, DENIED_NO_SESSION, 2),
            ("", REQUESTER_KIND_NONE, "", METHOD_CLASS_READ, DENIED_FOREIGN_HOST, 1),
            ("web", REQUESTER_KIND_NONE, "", METHOD_CLASS_WRITE, DENIED_ORIGIN, 1),
            ("web", REQUESTER_KIND_NONE, "", METHOD_CLASS_READ, OUTCOME_ALLOWED, 1),
            ("web", REQUESTER_KIND_USER, _BOB_USER_ID, METHOD_CLASS_READ, OUTCOME_ALLOWED, 2),
            ("web", REQUESTER_KIND_USER, _BOB_USER_ID, METHOD_CLASS_WEBSOCKET, OUTCOME_ALLOWED, 1),
            ("web", REQUESTER_KIND_USER, "user-eve-9", METHOD_CLASS_READ, DENIED_NO_GRANT, 1),
            ("files", REQUESTER_KIND_OWNER, "", METHOD_CLASS_WRITE, OUTCOME_ALLOWED, 1),
        ]
    )


def test_verify_counts_a_named_page_load_under_the_session_it_holds(tmp_path: Path) -> None:
    counter = RequestCounter(tmp_path / "events.jsonl")
    harness = _make_harness(tmp_path, request_counter=counter)
    _install_session(harness.client, "bob@example.com")

    harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST, uri=_naming("/x", _ERIN_USER_ID)))
    harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST, uri=_naming("/x", _BOB_USER_ID)))

    assert sorted(_counted_keys(counter)) == sorted(
        [
            ("web", REQUESTER_KIND_USER, _BOB_USER_ID, METHOD_CLASS_READ, DENIED_NO_SESSION, 1),
            ("web", REQUESTER_KIND_USER, _BOB_USER_ID, METHOD_CLASS_READ, OUTCOME_ALLOWED, 1),
        ]
    )


def test_verify_without_a_counter_still_answers(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")
    assert harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST)).status_code == 200


def test_verify_counts_the_agent_and_grants_denials_too(tmp_path: Path) -> None:
    # A bearer token with no agent access configured.
    unconfigured_counter = RequestCounter(tmp_path / "unconfigured.jsonl")
    unconfigured = _make_harness(tmp_path, request_counter=unconfigured_counter)
    unconfigured.client.get(
        "/_auth/verify", headers={**_verify_headers(host=_WEB_HOST), "Authorization": "Bearer not-a-token"}
    )
    assert _counted_keys(unconfigured_counter) == [
        ("web", REQUESTER_KIND_NONE, "", METHOD_CLASS_READ, DENIED_AGENT_ACCESS_UNCONFIGURED, 1)
    ]

    # A bearer token the admitter refuses, and one it admits.
    def _admit(token: str, service_name: str | None) -> AgentIdentity | None:
        return AgentIdentity("agent-7", "helper", "owner") if token == "good" else None

    agent_counter = RequestCounter(tmp_path / "agents.jsonl")
    client = _make_harness(tmp_path, request_counter=agent_counter, admit_agent=_admit).client
    client.get("/_auth/verify", headers={**_verify_headers(host=_WEB_HOST), "Authorization": "Bearer bad"})
    client.get("/_auth/verify", headers={**_verify_headers(host=_WEB_HOST), "Authorization": "Bearer good"})
    assert sorted(_counted_keys(agent_counter)) == sorted(
        [
            ("web", REQUESTER_KIND_NONE, "", METHOD_CLASS_READ, DENIED_AGENT_TOKEN, 1),
            ("web", REQUESTER_KIND_AGENT, "agent-7", METHOD_CLASS_READ, OUTCOME_ALLOWED, 1),
        ]
    )

    # A visitor while the grants file is malformed: refused, and counted under their id.
    misconfigured_counter = RequestCounter(tmp_path / "misconfigured.jsonl")
    misconfigured = _make_harness(tmp_path, grants_text="this is = not toml [", request_counter=misconfigured_counter)
    _install_session(misconfigured.client, "bob@example.com")
    assert misconfigured.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST)).status_code == 503
    assert _counted_keys(misconfigured_counter) == [
        ("web", REQUESTER_KIND_USER, _BOB_USER_ID, METHOD_CLASS_READ, DENIED_GRANTS_MISCONFIGURED, 1)
    ]


def test_an_unread_registry_answers_every_address_as_unavailable_rather_than_unshared(tmp_path: Path) -> None:
    counter = RequestCounter(tmp_path / "request_counts.jsonl")
    harness = _make_harness(tmp_path, request_counter=counter, get_registered_apps=lambda: None)
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True))

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(host=_WEB_HOST))

    page = resp.get_data(as_text=True)
    assert resp.status_code == 503
    assert _sentence_less_heading(page) == "This page isn't available right now"
    assert _buttons(page) == {"Try again": ""}
    assert [key[4] for key in _counted_keys(counter)] == [DENIED_REGISTRY_UNAVAILABLE]


def test_a_sign_in_that_lands_while_the_registry_is_unread_is_told_to_try_again(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, get_registered_apps=lambda: None)
    nonce = harness.pending_logins.mint(is_retry=False)

    resp = harness.client.get(
        f"/_auth/callback?token={_mint_handoff(nonce)}&state={nonce}&next=https://{_WEB_HOST}/panel"
    )

    page = resp.get_data(as_text=True)
    assert resp.status_code == 503
    assert _sentence_less_heading(page) == "This page isn't available right now"
    assert "Set-Cookie" not in resp.headers


def _loading_page(harness: _GatewayHarness, host: str, method: str = "GET") -> TestResponse:
    return harness.client.open("/_auth/loading", method=method, headers={"Host": host})


@pytest.mark.parametrize("method", ["GET", "POST", "PUT"])
def test_an_address_caddy_has_not_routed_yet_is_waited_on_then_reported_as_still_unavailable(
    tmp_path: Path, method: str
) -> None:
    harness = _make_harness(tmp_path)

    first = _loading_page(harness, _WEB_HOST, method)
    for _reload in range(20):
        harness.clock.now += 3.0
        last = _loading_page(harness, _WEB_HOST, method)

    assert first.status_code == last.status_code == 503
    assert _heading_and_sentence(first.get_data(as_text=True)) == (
        "Starting up…",
        "This page will open as soon as it's ready.",
    )
    assert 'http-equiv="refresh"' in first.get_data(as_text=True)
    assert _heading_and_sentence(last.get_data(as_text=True)) == (
        "This page still isn't available",
        "Let the person who shared it know.",
    )
    assert 'http-equiv="refresh"' not in last.get_data(as_text=True)
    assert _buttons(last.get_data(as_text=True)) == {"Try again": ""}


_OWNER_IDENTITY = render_identity_header(
    RequesterIdentity(user_id="user-owner-1", email="o@example.com", is_owner=True), is_from_web_client=False
)
_WORKSPACE_VISITOR_IDENTITY = render_identity_header(
    RequesterIdentity(user_id=_BOB_USER_ID, email="bob@example.com", is_owner=False), is_from_web_client=False
)
_WEB_ONLY_VISITOR_IDENTITY = render_identity_header(
    RequesterIdentity(user_id="user-carol-1", email="carol@example.com", is_owner=False), is_from_web_client=False
)
_AGENT_IDENTITY = render_agent_identity_header(AgentIdentity(agent_id="agt-1", agent_name="helper", granter="o"))


def _given_up_page(
    harness: _GatewayHarness, host: str, identity: str, fetch_destination: str, path: str = "/_auth/unresponsive"
) -> str:
    """The waiting page at ``path`` after a minute of reloads, as caddy forwards it with the verified identity."""
    headers = {"Host": host, IDENTITY_HEADER: identity, "Sec-Fetch-Dest": fetch_destination}
    harness.client.get(path, headers=headers)
    for _reload in range(20):
        harness.clock.now += 3.0
        resp = harness.client.get(path, headers=headers)
    assert resp.status_code == 503
    return resp.get_data(as_text=True)


_ASK_AN_AGENT_TO_RESTART = (
    "This app isn't responding",
    "Ask an agent in the workspace to restart it.",
)
_LET_THE_SHARER_KNOW = (_GAVE_UP, "Let the person who shared it know.")


@pytest.mark.parametrize(
    ("identity", "fetch_destination", "heading_and_sentence", "buttons"),
    [
        (
            _OWNER_IDENTITY,
            "document",
            _ASK_AN_AGENT_TO_RESTART,
            {"Try again": "", "Open the workspace": f"https://{_SHELL_HOST}/"},
        ),
        (_OWNER_IDENTITY, "iframe", _ASK_AN_AGENT_TO_RESTART, {"Try again": ""}),
        (
            _WORKSPACE_VISITOR_IDENTITY,
            "document",
            _ASK_AN_AGENT_TO_RESTART,
            {"Try again": "", "Open the workspace": f"https://{_SHELL_HOST}/"},
        ),
        (_WORKSPACE_VISITOR_IDENTITY, "iframe", _ASK_AN_AGENT_TO_RESTART, {"Try again": ""}),
        (_WEB_ONLY_VISITOR_IDENTITY, "document", _LET_THE_SHARER_KNOW, {"Try again": ""}),
        (_AGENT_IDENTITY, "document", _LET_THE_SHARER_KNOW, {"Try again": ""}),
    ],
    ids=[
        "owner",
        "owner-inside-a-window",
        "workspace-visitor",
        "workspace-visitor-inside-a-window",
        "visitor-of-this-app-only",
        "visiting-agent",
    ],
)
def test_the_not_responding_page_sends_whoever_may_open_the_workspace_to_its_agents_and_everyone_else_to_the_sharer(
    tmp_path: Path,
    identity: str,
    fetch_destination: str,
    heading_and_sentence: tuple[str, str],
    buttons: dict[str, str],
) -> None:
    harness = _make_harness(tmp_path)

    page = _given_up_page(harness, _WEB_HOST, identity, fetch_destination)

    assert _heading_and_sentence(page) == heading_and_sentence
    assert _buttons(page) == buttons


@pytest.mark.parametrize(
    ("identity", "sentence", "buttons"),
    [
        (
            _WORKSPACE_VISITOR_IDENTITY,
            "Ask an agent in the workspace to look into it.",
            {"Try again": "", "Open the workspace": f"https://{_SHELL_HOST}/"},
        ),
        (
            _WEB_ONLY_VISITOR_IDENTITY,
            "Let the person who shared it know.",
            {"Try again": ""},
        ),
    ],
    ids=["workspace-visitor", "visitor-of-this-app-only"],
)
def test_the_still_unavailable_page_sends_whoever_may_open_the_workspace_to_its_agents(
    tmp_path: Path, identity: str, sentence: str, buttons: dict[str, str]
) -> None:
    harness = _make_harness(tmp_path)

    page = _given_up_page(harness, _WEB_HOST, identity, "document", path="/_auth/loading")

    assert _heading_and_sentence(page) == ("This page still isn't available", sentence)
    assert _buttons(page) == buttons


_APPS_WITH_A_LOCAL_DOORWAY = [
    app if app.name != "machine" else RegisteredApp("machine", app.label, "127.0.0.1", 1990, is_grantable=False)
    for app in _APPS
]
_APPS_WITHOUT_A_DOORWAY = [app for app in _APPS if app.name != "machine"]
_RESTART_IN_STUDIO = "Open it in Imbue Studio to restart it."
_RESTART_IN_THE_DESKTOP_APP = "Open it in the Imbue Studio desktop app to restart it."
_OPEN_STUDIO = {"Try again": "", "Open Imbue Studio": f"{_CHROME_ORIGIN}/"}


@pytest.mark.parametrize("path", ["/_auth/unresponsive", "/_auth/loading"], ids=["not-responding", "not-routed"])
@pytest.mark.parametrize(
    ("identity", "launch_mode", "apps", "fetch_destination", "chrome_origin", "sentence", "buttons"),
    [
        (_OWNER_IDENTITY, "IMBUE_CLOUD", _APPS, "document", _CHROME_ORIGIN, _RESTART_IN_STUDIO, _OPEN_STUDIO),
        (_OWNER_IDENTITY, "IMBUE_CLOUD", _APPS, "iframe", _CHROME_ORIGIN, _RESTART_IN_STUDIO, {"Try again": ""}),
        (_OWNER_IDENTITY, "IMBUE_CLOUD", _APPS, "document", "", _RESTART_IN_STUDIO, {"Try again": ""}),
        (
            _OWNER_IDENTITY,
            "VULTR",
            _APPS,
            "document",
            _CHROME_ORIGIN,
            _RESTART_IN_THE_DESKTOP_APP,
            {"Try again": ""},
        ),
        (
            _OWNER_IDENTITY,
            "",
            _APPS_WITH_A_LOCAL_DOORWAY,
            "document",
            _CHROME_ORIGIN,
            _RESTART_IN_THE_DESKTOP_APP,
            {"Try again": ""},
        ),
        (_OWNER_IDENTITY, "", _APPS, "document", _CHROME_ORIGIN, _RESTART_IN_STUDIO, _OPEN_STUDIO),
        (_OWNER_IDENTITY, "", _APPS_WITHOUT_A_DOORWAY, "document", _CHROME_ORIGIN, _RESTART_IN_STUDIO, _OPEN_STUDIO),
        (
            _WORKSPACE_VISITOR_IDENTITY,
            "IMBUE_CLOUD",
            _APPS,
            "document",
            _CHROME_ORIGIN,
            "The workspace owner may need to restart it.",
            {"Try again": ""},
        ),
    ],
    ids=[
        "owner-imbue-cloud",
        "owner-imbue-cloud-inside-the-web-client",
        "owner-imbue-cloud-no-web-client",
        "owner-own-cloud",
        "owner-unlabelled-own-computer",
        "owner-unlabelled-machine",
        "owner-unlabelled-no-doorway",
        "workspace-visitor",
    ],
)
def test_a_workspace_whose_shell_is_down_sends_its_owner_to_whichever_imbue_studio_can_restart_it(
    tmp_path: Path,
    identity: str,
    launch_mode: str,
    apps: list[RegisteredApp],
    fetch_destination: str,
    chrome_origin: str,
    sentence: str,
    buttons: dict[str, str],
    path: str,
) -> None:
    harness = _make_harness(
        tmp_path, chrome_origin=chrome_origin, get_registered_apps=lambda: apps, launch_mode=launch_mode
    )

    page = _given_up_page(harness, _SHELL_HOST, identity, fetch_destination, path=path)

    assert _heading_and_sentence(page) == ("This workspace isn't responding", sentence)
    assert "Ask an agent in the workspace" not in page
    assert _buttons(page) == buttons


_WEB_CLIENT_MARK = "is_from_web_client"


def _owner_session(harness: _GatewayHarness) -> None:
    harness.client.set_cookie(
        SESSION_COOKIE_NAME, _session_cookie_for("owner@example.com", is_owner=True, user_id="user-owner-9c21")
    )


def test_verify_vouches_for_the_web_clients_call_to_a_workspace_route(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _owner_session(harness)

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_SHELL_HOST, method="PUT", uri="/api/workspace/profile?x=1", origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    assert resp.status_code == 200
    assert _identity_header(resp) == {
        "owner": True,
        "user_id": "user-owner-9c21",
        "email": "owner@example.com",
        _WEB_CLIENT_MARK: True,
    }


def test_verify_vouches_for_a_whole_workspace_grantee_as_it_does_for_the_owner(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_SHELL_HOST, method="GET", uri="/api/workspace/status", origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    assert resp.status_code == 200
    assert _identity_header(resp)[_WEB_CLIENT_MARK] is True
    assert _identity_header(resp)["owner"] is False


@pytest.mark.parametrize(
    ("host", "uri", "origin"),
    [
        # Another path of the same app.
        (_SHELL_HOST, "/api/chats", _CHROME_ORIGIN),
        (_SHELL_HOST, "/api/workspacex/profile", _CHROME_ORIGIN),
        # The workspace's own page, and a request that names no origin.
        (_SHELL_HOST, "/api/workspace/profile", f"https://{_SHELL_HOST}"),
        (_SHELL_HOST, "/api/workspace/profile", None),
        # An app a per-app grant admits a visitor to.
        (_WEB_HOST, "/api/workspace/profile", _CHROME_ORIGIN),
    ],
)
def test_verify_vouches_for_no_other_request(tmp_path: Path, host: str, uri: str, origin: str | None) -> None:
    harness = _make_harness(tmp_path)
    _owner_session(harness)

    resp = harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=host, method="PUT", uri=uri, origin=origin, accept="*/*")
    )

    assert resp.status_code == 200
    assert _WEB_CLIENT_MARK not in _identity_header(resp)


@pytest.mark.parametrize("origin", origins_that_look_like(_CHROME_ORIGIN))
def test_verify_vouches_for_no_origin_that_only_looks_like_the_web_clients(tmp_path: Path, origin: str) -> None:
    harness = _make_harness(tmp_path)
    _owner_session(harness)

    read = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_SHELL_HOST, method="GET", uri="/api/workspace/status", origin=origin, accept="*/*"
        ),
    )
    written = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_SHELL_HOST, method="PUT", uri="/api/workspace/profile", origin=origin, accept="*/*"
        ),
    )

    # A read is safe from any origin, and reaches the app without the word its guard admits another origin on.
    assert read.status_code == 200
    assert _WEB_CLIENT_MARK not in _identity_header(read)
    assert written.status_code == 403
    assert IDENTITY_HEADER not in written.headers


def test_verify_never_vouches_without_a_session_it_accepted(tmp_path: Path) -> None:
    """A program that is not a browser can send any Origin, and gains nothing by it."""
    harness = _make_harness(tmp_path)

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_SHELL_HOST, method="PUT", uri="/api/workspace/profile", origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    assert resp.status_code == 401
    assert IDENTITY_HEADER not in resp.headers


def test_verify_never_vouches_when_the_share_carries_no_web_client(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, chrome_origin="")
    _owner_session(harness)

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(host=_SHELL_HOST, method="GET", uri="/api/workspace/status", origin="", accept="*/*"),
    )

    assert resp.status_code == 200
    assert _WEB_CLIENT_MARK not in _identity_header(resp)


def test_verify_never_vouches_for_a_visiting_agent(tmp_path: Path) -> None:
    agent = AgentIdentity(agent_id="agent-1", agent_name="helper", granter="owner@example.com")
    harness = _make_harness(tmp_path, admit_agent=lambda token, service: agent)

    resp = harness.client.get(
        "/_auth/verify",
        headers={
            **_verify_headers(
                host=_SHELL_HOST, method="PUT", uri="/api/workspace/profile", origin=_CHROME_ORIGIN, accept="*/*"
            ),
            "Authorization": "Bearer admission-token",
        },
    )

    assert resp.status_code == 200
    assert _WEB_CLIENT_MARK not in _identity_header(resp)


# The machine origin

_SIGNED_ENVELOPE_URI = "/doorway/v1/signed"


def test_the_machine_origin_admits_the_owners_session(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _owner_session(harness)

    key = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_MACHINE_HOST, uri=f"{_SIGNED_ENVELOPE_URI}/key", origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )
    envelope = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_MACHINE_HOST, method="POST", uri=_SIGNED_ENVELOPE_URI, origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    for resp in (key, envelope):
        assert resp.status_code == 200
        assert _identity_header(resp) == {"owner": True, "user_id": "user-owner-9c21", "email": "owner@example.com"}


@pytest.mark.parametrize(
    ("email", "user_id"),
    [
        # Each holds a grant of the whole workspace, which admits them to every app, the shell included.
        ("bob@example.com", _BOB_USER_ID),
        ("erin@example.com", "user-erin-0001"),
    ],
)
def test_the_machine_origin_refuses_a_visitor_whatever_their_grant(tmp_path: Path, email: str, user_id: str) -> None:
    counter = RequestCounter(tmp_path / "events.jsonl")
    harness = _make_harness(tmp_path, request_counter=counter)
    harness.client.set_cookie(SESSION_COOKIE_NAME, _session_cookie_for(email, user_id=user_id))

    admitted_to_the_shell = harness.client.get("/_auth/verify", headers=_verify_headers(host=_SHELL_HOST))
    read = harness.client.get(
        "/_auth/verify", headers=_verify_headers(host=_MACHINE_HOST, uri=f"{_SIGNED_ENVELOPE_URI}/key")
    )
    written = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_MACHINE_HOST, method="POST", uri=_SIGNED_ENVELOPE_URI, origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    assert admitted_to_the_shell.status_code == 200
    for resp in (read, written):
        assert resp.status_code == 403
        assert IDENTITY_HEADER not in resp.headers
    assert sorted(_counted_keys(counter)) == sorted(
        [
            ("system_interface", REQUESTER_KIND_USER, user_id, METHOD_CLASS_READ, OUTCOME_ALLOWED, 1),
            ("machine", REQUESTER_KIND_USER, user_id, METHOD_CLASS_READ, DENIED_NO_GRANT, 1),
            ("machine", REQUESTER_KIND_USER, user_id, METHOD_CLASS_WRITE, DENIED_NO_GRANT, 1),
        ]
    )


def test_the_machine_origin_refuses_a_visitor_before_it_reads_the_grants_file(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path, grants_text="this is = not toml [")
    _install_session(harness.client, "bob@example.com")

    resp = harness.client.get("/_auth/verify", headers=_verify_headers(host=_MACHINE_HOST))

    assert resp.status_code == 403


def test_the_machine_origin_refuses_a_visiting_agent_without_asking_what_its_grant_admits(tmp_path: Path) -> None:
    asked: list[str | None] = []

    def _admit_everywhere(token: str, service_name: str | None) -> AgentIdentity | None:
        asked.append(service_name)
        return AgentIdentity(agent_id="agent-1", agent_name="helper", granter="owner@example.com")

    counter = RequestCounter(tmp_path / "events.jsonl")
    harness = _make_harness(tmp_path, admit_agent=_admit_everywhere, request_counter=counter)
    bearer = {"Authorization": "Bearer admission-token"}

    admitted_to_the_shell = harness.client.get(
        "/_auth/verify", headers={**_verify_headers(host=_SHELL_HOST), **bearer}
    )
    refused = harness.client.get(
        "/_auth/verify",
        headers={**_verify_headers(host=_MACHINE_HOST, method="POST", uri=_SIGNED_ENVELOPE_URI), **bearer},
    )
    # The owner's session does not carry a token past the rule either.
    _owner_session(harness)
    refused_beside_a_session = harness.client.get(
        "/_auth/verify", headers={**_verify_headers(host=_MACHINE_HOST), **bearer}
    )

    assert admitted_to_the_shell.status_code == 200
    assert refused.status_code == 403
    assert refused_beside_a_session.status_code == 403
    assert IDENTITY_HEADER not in refused.headers
    assert asked == ["system_interface"]
    assert sorted(_counted_keys(counter)) == sorted(
        [
            ("system_interface", REQUESTER_KIND_AGENT, "agent-1", METHOD_CLASS_READ, OUTCOME_ALLOWED, 1),
            ("machine", REQUESTER_KIND_NONE, "", METHOD_CLASS_WRITE, DENIED_AGENT_TOKEN, 1),
            ("machine", REQUESTER_KIND_NONE, "", METHOD_CLASS_READ, DENIED_AGENT_TOKEN, 1),
        ]
    )


def test_the_machine_origin_refuses_a_bearer_token_where_agent_access_is_not_configured(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    resp = harness.client.get(
        "/_auth/verify", headers={**_verify_headers(host=_MACHINE_HOST), "Authorization": "Bearer admission-token"}
    )

    assert resp.status_code == 403


def test_the_machine_origin_lets_no_request_through_without_a_session(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)

    fetched = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_MACHINE_HOST, method="POST", uri=_SIGNED_ENVELOPE_URI, origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )
    # Caddy answers the web client's permission check for this origin itself; one that reached the auth step
    # anyway is held to the session like any other request, where an app's is let through for the app to answer.
    permission_check = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_MACHINE_HOST, method="OPTIONS", uri=_SIGNED_ENVELOPE_URI, origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    assert fetched.status_code == 401
    assert permission_check.status_code == 401


def test_the_machine_origin_serves_no_workspace_route_the_gateway_vouches_for(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _owner_session(harness)

    resp = harness.client.get(
        "/_auth/verify",
        headers=_verify_headers(
            host=_MACHINE_HOST, method="PUT", uri="/api/workspace/profile", origin=_CHROME_ORIGIN, accept="*/*"
        ),
    )

    assert resp.status_code == 200
    assert _WEB_CLIENT_MARK not in _identity_header(resp)


def test_health_tells_the_owner_alone_the_machine_origins_label(tmp_path: Path) -> None:
    harness = _make_harness(tmp_path)
    _owner_session(harness)

    owner_detail = harness.client.get("/_health", headers={"Origin": _CHROME_ORIGIN}).get_json()

    assert owner_detail["services"]["machine"] == "machine-mach1111"

    _install_session(harness.client, "bob@example.com")
    assert "services" not in harness.client.get("/_health").get_json()
