"""The gateway's HTTP surface: caddy's forward_auth backend + the login callback.

Every request to a shared origin passes through ``/_auth/verify`` (session
cookie verified, identity re-checked against the grants file, Origin policy
enforced, session cookie stripped from what the service sees, the verified
identity handed on as ``X-Imbue-Identity``). A visiting agent presents a bearer
admission token instead of a cookie; ``admit_agent`` resolves it against the
agent grants and the agent's scope, and the identity handed on names the agent
rather than an account. Visitors without a session are
bounced to the accounts broker and land back on ``/_auth/callback``, which
verifies the broker's handoff token and sets the workspace session cookie. A
callback whose nonce or token no longer verifies (a reopened link, a slow
redirect) heals itself: a visitor who already holds a session is sent on, and
anyone else is sent through the broker once more; only a second failure shows
the "Sign-in link expired" page.

``GET /connect-info`` is the one route for the Screen service alone: it lives on the
loopback port caddy never routes a visitor to (caddy reaches this app only for
``/_auth/*``, ``/_agent/*`` and ``/_health``), and answers the relay credential and the media candidates.
"""

import base64
import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlencode
from urllib.parse import urlsplit

from flask import Flask
from flask import Response
from flask import request
from share_grants.grants import Grants
from share_grants.grants import GrantsError
from share_grants.grants import load_grants
from share_grants.grants import upgrade_invites_in_file
from werkzeug.datastructures import Headers

from share_gateway.caddyfile import RegisteredApp
from share_gateway.caddyfile import build_grantable_service_names
from share_gateway.caddyfile import build_internal_app_names
from share_gateway.caddyfile import build_label_to_name
from share_gateway.caddyfile import build_link_shareable_service_names
from share_gateway.handoff import HandoffVerificationError
from share_gateway.handoff import JwksCache
from share_gateway.handoff import SingleUseJtiRegistry
from share_gateway.handoff import verify_handoff_token
from share_gateway.hostnames import service_for_host
from share_gateway.identity import AgentIdentity
from share_gateway.identity import IDENTITY_HEADER
from share_gateway.identity import RequesterIdentity
from share_gateway.identity import bearer_token_from_headers
from share_gateway.identity import render_agent_identity_header
from share_gateway.identity import render_identity_header
from share_gateway.link_events import LINK_ADMITTED
from share_gateway.link_events import write_link_event
from share_gateway.log import log
from share_gateway.materials import ShareMaterials
from share_gateway.origin_policy import is_request_origin_allowed
from share_gateway.request_counts import DENIED_AGENT_ACCESS_UNCONFIGURED
from share_gateway.request_counts import DENIED_AGENT_TOKEN
from share_gateway.request_counts import DENIED_FOREIGN_HOST
from share_gateway.request_counts import DENIED_GRANTS_MISCONFIGURED
from share_gateway.request_counts import DENIED_NO_GRANT
from share_gateway.request_counts import DENIED_NO_SESSION
from share_gateway.request_counts import DENIED_ORIGIN
from share_gateway.request_counts import OUTCOME_ALLOWED
from share_gateway.request_counts import REQUESTER_KIND_AGENT
from share_gateway.request_counts import REQUESTER_KIND_NONE
from share_gateway.request_counts import REQUESTER_KIND_OWNER
from share_gateway.request_counts import REQUESTER_KIND_USER
from share_gateway.request_counts import RequestCounter
from share_gateway.request_counts import classify_method
from share_gateway.session_cookie import mint_session_cookie_value
from share_gateway.session_cookie import set_session_cookie
from share_gateway.session_cookie import strip_session_cookie
from share_gateway.session_cookie import verify_session_from_cookies
from share_gateway.web_client import MACHINE_ORIGIN_APP_NAME
from share_gateway.web_client import is_web_client_route_request
from share_gateway.web_client import split_expected_user_id

_PENDING_LOGIN_TTL_SECONDS = 600.0

# The workspace shell service name; used to report backend readiness in the
# authenticated /_health detail.
_SYSTEM_INTERFACE_SERVICE_NAME = "system_interface"

# The workspace shell service; its label origin is the safe post-login landing
# spot when a visitor's ``next`` cannot be honored (the bare domain no longer
# routes).
_SHELL_SERVICE_NAME = "system_interface"

# The stylesheet the gateway's own pages inline; the page policy admits it by hash.
_PAGE_STYLE = (
    "body{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;\n"
    "height:100vh;margin:0;color:#334155}div{text-align:center}"
)
_PAGE_STYLE_HASH = base64.b64encode(hashlib.sha256(_PAGE_STYLE.encode("utf-8")).digest()).decode("ascii")

# The gateway's own pages load nothing but their inline stylesheet. Stated in
# full here because the frame-ancestors policy caddy adds governs embedding
# only; the two headers compose by intersection.
PAGE_CONTENT_SECURITY_POLICY = (
    f"default-src 'none'; style-src 'sha256-{_PAGE_STYLE_HASH}'; base-uri 'none'; form-action 'none'"
)

_LOADING_PAGE = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta http-equiv="refresh" content="3">
<title>Loading...</title>
<style>{_PAGE_STYLE}</style></head>
<body><div><h1>Starting up&hellip;</h1>
<p>This service is not ready yet. The page retries automatically.</p></div></body></html>
"""

_FORBIDDEN_PAGE = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Not shared with you</title>
<style>{_PAGE_STYLE}</style></head>
<body><div><h1>Not shared with you</h1>
<p>This workspace exists, but your account has not been granted access to this page.</p></div></body></html>
"""

_EXPIRED_LOGIN_PAGE = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Sign-in link expired</title>
<style>{_PAGE_STYLE}</style></head>
<body><div><h1>Sign-in link expired</h1>
<p>This sign-in link was already used or has expired. Open the workspace link again.</p></div></body></html>
"""

_MISCONFIGURED_PAGE = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Sharing is misconfigured</title>
<style>{_PAGE_STYLE}</style></head>
<body><div><h1>Sharing is misconfigured</h1>
<p>This workspace's sharing settings could not be read, so nobody can be let in right now.
The workspace owner needs to fix the workspace's sharing settings.</p></div></body></html>
"""


def _html_page(page: str, status: int) -> Response:
    """One of the gateway's own pages, under the policy that admits exactly its contents."""
    return Response(
        page, status=status, mimetype="text/html", headers={"Content-Security-Policy": PAGE_CONTENT_SECURITY_POLICY}
    )


class PendingLogin:
    """One in-flight broker login, bound server-side to where it was going.

    ``is_target_known`` says whether the login began on one of this
    workspace's own origins; then ``service_name`` is the service that origin
    serves (None only for the gateway's auth label, which serves no app) and
    ``next_url`` the validated address to land on. An unknown target has an
    empty ``next_url`` and lands on the shell. The callback authorizes against
    these, never against anything in its own query.
    """

    def __init__(
        self, created_at: float, is_retry: bool, is_target_known: bool, service_name: str | None, next_url: str
    ) -> None:
        self.created_at = created_at
        self.is_retry = is_retry
        self.is_target_known = is_target_known
        self.service_name = service_name
        self.next_url = next_url


class PendingLoginRegistry:
    """Nonces for in-flight broker logins: minted at redirect time, consumed once at the callback."""

    def __init__(self) -> None:
        self._pending_login_by_nonce: dict[str, PendingLogin] = {}
        self._lock = threading.Lock()

    def mint(self, is_retry: bool, is_target_known: bool, service_name: str | None, next_url: str) -> str:
        """Mint a fresh nonce bound to the login's resolved service and validated return address.

        Pending logins live in memory only, so a gateway restart drops every
        one of them and their callbacks take the unknown-nonce retry.
        """
        # A retry nonce marks the one self-heal round trip a failed callback
        # gets: when the callback that consumes it fails too, the visitor sees
        # the expired-link page instead of being bounced to the broker again.
        nonce = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._lock:
            self._pending_login_by_nonce = {
                pending_nonce: pending_login
                for pending_nonce, pending_login in self._pending_login_by_nonce.items()
                if now - pending_login.created_at < _PENDING_LOGIN_TTL_SECONDS
            }
            self._pending_login_by_nonce[nonce] = PendingLogin(
                created_at=now,
                is_retry=is_retry,
                is_target_known=is_target_known,
                service_name=service_name,
                next_url=next_url,
            )
        return nonce

    def consume(self, nonce: str) -> PendingLogin | None:
        """Take the pending login for ``nonce`` (single-use); None when unknown, already consumed, or expired."""
        with self._lock:
            pending_login = self._pending_login_by_nonce.pop(nonce, None)
        if pending_login is None or time.monotonic() - pending_login.created_at >= _PENDING_LOGIN_TTL_SECONDS:
            return None
        return pending_login


class _OncePerVersionWarning:
    """Logs a warning about one version (mtime) of a file once, not on every read until its writer rewrites it.

    The same pattern as the shell's reader of this grants file
    (``system_interface/shell/share_grants.py``); copied rather than imported,
    since the gateway does not depend on the shell.
    """

    def __init__(self) -> None:
        self._warned_version: int | None = None
        self._lock = threading.Lock()

    def warn(self, version: int | None, message: str) -> None:
        with self._lock:
            if version is not None and self._warned_version == version:
                return
            self._warned_version = version
        log(message)

    def forget(self) -> None:
        """A good read: the next bad version is warned about again."""
        with self._lock:
            self._warned_version = None


def _file_version(path: Path) -> int | None:
    """A file's version (its mtime), or None when it cannot be stat-ed (then every read warns)."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _is_html_navigation(method: str, accept_header: str, is_websocket_upgrade: bool) -> bool:
    return method.upper() == "GET" and not is_websocket_upgrade and "text/html" in accept_header.lower()


def forwarded_client_ip(headers: Headers | Mapping[str, str]) -> str:
    """The real client address of the request being verified, or '' when unknown.

    frpc stamps each spliced connection with PROXY protocol, so caddy's
    X-Forwarded-For on the auth subrequest carries the address the relay saw
    (the visitor or scanner), not frpc's loopback. The first entry is the
    client; later entries would be intermediaries appending.
    """
    forwarded_for = headers.get("X-Forwarded-For", "")
    return forwarded_for.split(",")[0].strip() if forwarded_for else ""


def _requested_url(host: str, forwarded_uri: str) -> str:
    uri = forwarded_uri if forwarded_uri.startswith("/") else "/"
    return f"https://{host}{uri}"


def _requester_of(identity: RequesterIdentity | None) -> tuple[str, str]:
    """The requester kind and id a request holding ``identity``'s session is counted under."""
    if identity is None:
        return REQUESTER_KIND_NONE, ""
    if identity.is_owner:
        return REQUESTER_KIND_OWNER, ""
    return REQUESTER_KIND_USER, identity.user_id


def build_gateway_app(
    materials: ShareMaterials,
    grants_path: Path,
    signing_secret: str,
    jwks_cache: JwksCache,
    jti_registry: SingleUseJtiRegistry,
    pending_logins: PendingLoginRegistry,
    auth_label: str,
    # Reads the registered services (from apps.toml) fresh on each call, so a
    # service registered while shared is recognized without rebuilding the app.
    # Grants are keyed by service name, not label.
    get_registered_apps: Callable[[], Sequence[RegisteredApp]],
    # The current relay credential and media candidates for the Screen service (share_gateway.connect_info),
    # read fresh on each call so an assignment re-poll or a credential refresh shows at once.
    get_connect_info: Callable[[], dict[str, object]],
    # Resolves a bearer admission token to the visiting agent's identity when
    # its scope admits the named service; None answers 403. Absent (older
    # callers, tests of the human path), every bearer request is refused.
    admit_agent: Callable[[str, str | None], AgentIdentity | None] | None = None,
    # Counts every request the verify handler answers (request_counts.py); None counts nothing (tests of the
    # routes alone).
    request_counter: RequestCounter | None = None,
    # Where a link admission is recorded as a ``link_admitted`` event (link_events.py), the timed record the
    # ``link-sharing monitor`` reads; None records nothing (tests of the routes alone).
    link_events_dir: Path | None = None,
) -> Flask:
    app = Flask(__name__)
    workspace_domain = materials.workspace_domain
    auth_origin = f"https://{auth_label}.{workspace_domain}"
    chrome_origin = materials.chrome_origin

    auth_host = f"{auth_label}.{workspace_domain}"
    workspace_wildcard_warning = _OncePerVersionWarning()
    recorded_link_admissions: set[tuple[str, str]] = set()
    recorded_link_admissions_lock = threading.Lock()

    def _load_grants() -> Grants:
        """Read the grants file fresh (raising GrantsError when it fails closed), warning once per version of a
        file that puts the link-only wildcard at workspace level, where it is kept but never honored."""
        grants = load_grants(grants_path)
        if grants.ignored_workspace_wildcard:
            workspace_wildcard_warning.warn(
                _file_version(grants_path),
                f'Ignored the link-only "*" under [workspace] in {grants_path}: link-only access is per app only, '
                "so it opens nothing until it moves to an app's own [services.<name>] table",
            )
        else:
            workspace_wildcard_warning.forget()
        return grants

    def _grantable_and_link_shareable(apps: Sequence[RegisteredApp]) -> tuple[frozenset[str], frozenset[str]]:
        return build_grantable_service_names(apps), build_link_shareable_service_names(apps)

    def _record_link_admission(service_name: str | None, user_id: str, email: str) -> None:
        """Record the first wildcard-only admission for this app and person in this gateway run."""
        if service_name is None:
            return
        admission_key = (service_name, user_id)
        with recorded_link_admissions_lock:
            if admission_key in recorded_link_admissions:
                return
            recorded_link_admissions.add(admission_key)
        log(f"Admitted {user_id} <{email}> to {service_name} by its link-only setting")
        if link_events_dir is not None:
            write_link_event(
                link_events_dir,
                LINK_ADMITTED,
                {"app": service_name, "user_id": user_id, "email": email},
            )

    def _forbidden() -> Response:
        return _html_page(_FORBIDDEN_PAGE, status=403)

    def _expired_login() -> Response:
        return _html_page(_EXPIRED_LOGIN_PAGE, status=403)

    def _misconfigured() -> Response:
        return _html_page(_MISCONFIGURED_PAGE, status=503)

    def _apply_health_cors(response: Response) -> Response:
        """Echo the hosted-chrome origin so it can probe /_health with credentials.

        Only the configured chrome origin is allowed, and only for the health
        probe; every other cross-origin fetch is left to the browser's default
        (no header = blocked). Credentialed CORS forbids the ``*`` wildcard, so
        the exact origin is echoed and ``Vary: Origin`` keeps caches honest.
        """
        request_origin = request.headers.get("Origin", "")
        if chrome_origin and request_origin == chrome_origin:
            response.headers["Access-Control-Allow-Origin"] = chrome_origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Vary"] = "Origin"
        return response

    # Denials are the traffic worth seeing (scanner probes, revoked visitors,
    # unknown hostnames); allowed requests stay unlogged. The client address
    # is the real one the relay saw, via frpc's PROXY protocol stamp.
    def _log_denied(reason: str, host: str) -> None:
        client_ip = forwarded_client_ip(request.headers) or "unknown-client"
        log(f"Denied {client_ip} -> {host or '(no host)'}: {reason}")

    @app.get("/_auth/healthz")
    def healthz() -> Response:
        return Response("ok", status=200, mimetype="text/plain")

    @app.route("/_health", methods=["GET", "OPTIONS"])
    def health() -> Response:
        # Reachable at every workspace origin (routed site-wide in caddy) so the
        # hosted chrome can probe a workspace it has an origin for. A CORS
        # preflight is answered outright.
        if request.method == "OPTIONS":
            preflight = Response(status=204)
            preflight.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
            return _apply_health_cors(preflight)
        identity = verify_session_from_cookies(signing_secret, request.cookies, workspace_domain)
        if identity is None:
            # Bare liveness: the gateway (hence the tunnel) is up. No detail
            # without a session -- the workspace host id is a capability, but
            # backend/service state is not leaked to an unauthenticated probe.
            return _apply_health_cors(Response(status=204))
        label_to_name = build_label_to_name(get_registered_apps())
        is_backend_registered = _SYSTEM_INTERFACE_SERVICE_NAME in label_to_name.values()
        detail = {
            "gateway": "ok",
            "backend": "ok" if is_backend_registered else "starting",
            "owner": identity.is_owner,
            # Whose session this browser holds, which the web client compares with the account its page shows
            # before it signs a frame in again as that account (web_client.py).
            "user_id": identity.user_id,
        }
        if identity.is_owner:
            # The owner's chrome needs the service origins (unguessable labels)
            # to reach individual services -- most importantly the shell, which
            # serves the workspace routes. Only the owner gets the map; a
            # visitor sees just liveness, backend and whose session it is.
            detail["services"] = {name: label for label, name in label_to_name.items()}
            # The gateway's own agent routes answer only at its auth address, which the owner's
            # page of another origin has no other way to learn.
            detail["auth_label"] = auth_label
        return _apply_health_cors(Response(_json_body(detail), mimetype="application/json"))

    @app.get("/connect-info")
    def connect_info() -> Response:
        # A relay credential is a bearer token: nothing may cache it on the way to the Screen service.
        return Response(
            _json_body(get_connect_info()), mimetype="application/json", headers={"Cache-Control": "no-store"}
        )

    @app.get("/_auth/loading")
    def loading() -> Response:
        return _html_page(_LOADING_PAGE, status=503)

    @app.get("/_auth/verify")
    def verify() -> Response:
        host = request.headers.get("X-Forwarded-Host", "")
        method = request.headers.get("X-Forwarded-Method", "GET")
        forwarded_uri = request.headers.get("X-Forwarded-Uri", "/")
        registered_apps = get_registered_apps()
        label_to_name = build_label_to_name(registered_apps)
        is_ours, service_name = service_for_host(host, workspace_domain, label_to_name, auth_label)
        # The machine origin carries the owner's signed requests to the doorway that serves this workspace, and
        # nothing else passes: not a visitor's session, a visiting agent's token or a permission check, whatever
        # a grant says. Both ways in below (the bearer token and the session) ask this before they admit.
        is_owner_only = service_name == MACHINE_ORIGIN_APP_NAME

        # Upgrade is hop-by-hop, so caddy passes it explicitly (see the
        # forward_auth block in the rendered Caddyfile).
        is_websocket_upgrade = request.headers.get("X-Forwarded-Upgrade", "").lower() == "websocket"
        method_class = classify_method(method, is_websocket_upgrade)

        def _counted(response: Response, requester_kind: str, requester_id: str, outcome: str) -> Response:
            if request_counter is not None:
                request_counter.record(service_name or "", requester_kind, requester_id, method_class, outcome)
            return response

        if not is_ours:
            _log_denied("hostname is not one of this workspace's origins", host)
            return _counted(_forbidden(), REQUESTER_KIND_NONE, "", DENIED_FOREIGN_HOST)

        origin_header = request.headers.get("Origin")
        bearer_token = bearer_token_from_headers(request.headers.get("Authorization"))
        if bearer_token is None and not is_request_origin_allowed(
            method,
            origin_header,
            is_websocket_upgrade,
            workspace_domain,
            label_to_name,
            auth_label,
            chrome_origin,
        ):
            _log_denied("request Origin is not allowed", host)
            return _counted(_forbidden(), REQUESTER_KIND_NONE, "", DENIED_ORIGIN)

        # A CORS preflight from the hosted chrome must reach the service so it
        # can answer with its CORS headers -- and preflights never carry
        # credentials, so the session check below would bounce them. Allowing
        # the preflight through exposes nothing: the actual request that
        # follows it is session-checked as usual.
        if method.upper() == "OPTIONS" and chrome_origin and origin_header == chrome_origin and not is_owner_only:
            return _counted(Response(status=200), REQUESTER_KIND_NONE, "", OUTCOME_ALLOWED)

        cookie_header = request.headers.get("Cookie", "")

        # A visiting agent presents its admission token as a bearer header. It
        # is never ambient, so the Origin policy above is moot for it (the
        # policy guards browsers' automatically attached cookies); the token
        # alone is checked, against the agent grants rather than the human
        # ones, and the agent's scope decides which origins it may reach.
        if bearer_token is not None:
            if is_owner_only:
                _log_denied(
                    "bearer token presented to the machine origin, which admits the owner's session alone", host
                )
                return _counted(
                    Response("forbidden", status=403, mimetype="text/plain"),
                    REQUESTER_KIND_NONE,
                    "",
                    DENIED_AGENT_TOKEN,
                )
            if admit_agent is None:
                _log_denied("bearer token presented but agent access is not configured", host)
                return _counted(
                    Response("authentication required", status=401, mimetype="text/plain"),
                    REQUESTER_KIND_NONE,
                    "",
                    DENIED_AGENT_ACCESS_UNCONFIGURED,
                )
            agent_identity = admit_agent(bearer_token, service_name)
            if agent_identity is None:
                _log_denied("bearer token is not a valid admission token for this origin", host)
                return _counted(
                    Response("forbidden", status=403, mimetype="text/plain"),
                    REQUESTER_KIND_NONE,
                    "",
                    DENIED_AGENT_TOKEN,
                )
            return _counted(
                Response(
                    status=200,
                    headers={
                        "X-Share-Filtered-Cookie": strip_session_cookie(cookie_header),
                        IDENTITY_HEADER: render_agent_identity_header(agent_identity),
                    },
                ),
                REQUESTER_KIND_AGENT,
                agent_identity.agent_id,
                OUTCOME_ALLOWED,
            )

        identity = verify_session_from_cookies(signing_secret, request.cookies, workspace_domain)
        accept_header = request.headers.get("Accept", "")
        is_html_navigation = _is_html_navigation(method, accept_header, is_websocket_upgrade)
        requester_kind, requester_id = _requester_of(identity)

        # A page load the web client named its account on is signed in again as that account when the session is
        # anyone else's (web_client.py says why), and is otherwise sent on without the name.
        expected_user_id, uri_without_expected_user_id = split_expected_user_id(forwarded_uri)
        if expected_user_id is not None and is_html_navigation:
            requested_url = _requested_url(host, uri_without_expected_user_id)
            if identity is not None and identity.user_id == expected_user_id:
                return _counted(
                    Response(status=302, headers={"Location": requested_url}),
                    requester_kind,
                    requester_id,
                    OUTCOME_ALLOWED,
                )
            return _counted(
                _redirect_to_broker(
                    requested_url, is_confirmed=False, is_retry=False, expected_user_id=expected_user_id
                ),
                requester_kind,
                requester_id,
                DENIED_NO_SESSION,
            )

        if identity is None:
            if is_html_navigation:
                return _counted(
                    _redirect_to_broker(
                        _requested_url(host, forwarded_uri), is_confirmed=False, is_retry=False, expected_user_id=None
                    ),
                    REQUESTER_KIND_NONE,
                    "",
                    DENIED_NO_SESSION,
                )
            _log_denied("no session on a non-HTML request", host)
            return _counted(
                Response("authentication required", status=401, mimetype="text/plain"),
                REQUESTER_KIND_NONE,
                "",
                DENIED_NO_SESSION,
            )

        # The owner reaches every origin of their own workspace regardless of
        # the grants file (the broker vouched for ownership by user id). A
        # non-owner is re-checked against the grants file on every request so
        # revocation is instant; a malformed or missing grants file fails closed.
        if not identity.is_owner:
            if is_owner_only:
                _log_denied("session is not the owner's, and the machine origin admits the owner alone", host)
                return _counted(_forbidden(), requester_kind, requester_id, DENIED_NO_GRANT)
            try:
                grants = _load_grants()
            except GrantsError as exc:
                _log_denied(f"grants file is missing or malformed (failing closed): {exc}", host)
                return _counted(_misconfigured(), requester_kind, requester_id, DENIED_GRANTS_MISCONFIGURED)
            grantable_service_names, link_shareable_service_names = _grantable_and_link_shareable(registered_apps)
            if not grants.allows(
                identity.user_id,
                identity.email,
                service_name,
                grantable_service_names,
                link_shareable_service_names,
            ):
                _log_denied("session identity has no grant admitting it to this service", host)
                return _counted(_forbidden(), requester_kind, requester_id, DENIED_NO_GRANT)
            if not grants.allows(
                identity.user_id,
                identity.email,
                service_name,
                grantable_service_names,
                frozenset(),
            ):
                _record_link_admission(service_name, identity.user_id, identity.email)
            _upgrade_invite(grants, identity)

        # Expose the caller's identity so caddy can copy it to the backend. It is
        # authoritative because the gateway sets it after verifying the signed
        # session, and caddy strips any inbound copy before the forward_auth
        # subrequest.
        is_from_web_client = is_web_client_route_request(
            chrome_origin,
            origin_header,
            forwarded_uri,
            is_app_internal=service_name in build_internal_app_names(registered_apps),
        )
        response_headers = {
            "X-Share-Filtered-Cookie": strip_session_cookie(cookie_header),
            IDENTITY_HEADER: render_identity_header(identity, is_from_web_client),
        }
        return _counted(Response(status=200, headers=response_headers), requester_kind, requester_id, OUTCOME_ALLOWED)

    @app.get("/_auth/callback")
    def callback() -> Response:
        token = request.args.get("token", "")
        state = request.args.get("state", "")
        pending_login = pending_logins.consume(state) if state else None
        if pending_login is None:
            # Nothing was bound server-side for this nonce (expired, replayed,
            # or minted before a gateway restart), so the broker-echoed ``next``
            # is the only hint left. It authorizes nothing here: the recovery
            # validates it and binds it to a fresh nonce, exactly as a visit to
            # that origin would, and the login that follows is checked against
            # that binding.
            return _recover_from_failed_handoff(
                "callback nonce is unknown, already used, or expired", request.args.get("next", ""), None
            )
        # From here on the login's target is the one bound when its nonce was
        # minted; the callback's own ``next`` is never read.
        next_url = pending_login.next_url
        if not token:
            return _recover_from_failed_handoff("callback carries no handoff token", next_url, pending_login)
        try:
            handoff = verify_handoff_token(
                token=token,
                expected_nonce=state,
                workspace_domain=workspace_domain,
                jwks_cache=jwks_cache,
                jti_registry=jti_registry,
            )
        except HandoffVerificationError as exc:
            return _recover_from_failed_handoff(f"handoff token failed verification: {exc}", next_url, pending_login)
        try:
            grants = _load_grants()
        except GrantsError as exc:
            _log_denied(f"grants file is missing or malformed (failing closed): {exc}", auth_host)
            return _misconfigured()
        # The owner always has access regardless of the grants file (the broker
        # vouched for ownership by user id, so an owner never needs an explicit
        # grant to reach their own workspace). Non-owners still need a grant.
        if not handoff.is_owner:
            grantable_service_names, link_shareable_service_names = _grantable_and_link_shareable(
                get_registered_apps()
            )
            if pending_login.is_target_known:
                is_allowed = grants.allows(
                    handoff.user_id,
                    handoff.email,
                    pending_login.service_name,
                    grantable_service_names,
                    link_shareable_service_names,
                )
            else:
                # No app to authorize against: only an explicit grant somewhere
                # counts (never a link-only wildcard), and the visitor lands on
                # the shell, where their grant decides what they see.
                is_allowed = grants.allows_any(handoff.user_id, handoff.email, grantable_service_names)
            if not is_allowed:
                _log_denied(
                    f"signed-in account {handoff.user_id} has no grant admitting it to "
                    f"{_describe_target(pending_login)}",
                    auth_host,
                )
                return _forbidden()
            if pending_login.is_target_known and not grants.allows(
                handoff.user_id, handoff.email, pending_login.service_name, grantable_service_names, frozenset()
            ):
                _record_link_admission(pending_login.service_name, handoff.user_id, handoff.email)
        _upgrade_invite(grants, handoff)

        response = Response(status=302, headers={"Location": _post_login_redirect_target(next_url)})
        set_session_cookie(
            response, mint_session_cookie_value(signing_secret, handoff, workspace_domain), workspace_domain
        )
        return response

    def _recover_from_failed_handoff(reason: str, next_url: str, pending_login: PendingLogin | None) -> Response:
        # A callback that cannot be verified is usually benign -- a reopened
        # link, a back button, a redirect that outlived the 60-second token, a
        # new account's sign-up that outlived the 600-second nonce -- so rather
        # than a dead end: a visitor who already holds a session is simply sent
        # on, and anyone else gets exactly one more trip through the broker (on
        # a retry nonce). A retry that fails again is the end. ``next_url`` is
        # the pending login's bound address when there is one, else the
        # broker-echoed hint; either way it is validated before it is used.
        is_retry = pending_login is not None and pending_login.is_retry
        _log_denied(reason, auth_host)
        if verify_session_from_cookies(signing_secret, request.cookies, workspace_domain) is not None:
            return Response(status=302, headers={"Location": _post_login_redirect_target(next_url)})
        if is_retry:
            return _expired_login()
        return _redirect_to_broker(next_url, is_confirmed=True, is_retry=True, expected_user_id=None)

    def _post_login_redirect_target(next_url: str) -> str:
        # Bounce onward to the origin the visitor was reaching, but only if it
        # is genuinely one of this workspace's own origins. The bare domain no
        # longer routes, so the safe fallback is the shell (system_interface)
        # label origin; failing that, the workspace's own shell service simply
        # is not registered and there is nowhere sensible to land.
        validated_next_url, _service_name = _service_for_workspace_url(next_url)
        if validated_next_url is not None:
            return validated_next_url
        label_to_name = build_label_to_name(get_registered_apps())
        shell_label = next((label for label, name in label_to_name.items() if name == _SHELL_SERVICE_NAME), None)
        return f"https://{shell_label}.{workspace_domain}/" if shell_label else auth_origin

    def _redirect_to_broker(
        next_url: str,
        is_confirmed: bool,
        is_retry: bool,
        # The account the web client's page shows, which the broker signs in without asking which account to go on
        # as when it is the one its session holds.
        expected_user_id: str | None,
    ) -> Response:
        # The one place a login's target is decided: ``next_url`` is validated
        # as one of this workspace's own origins and bound, with the service it
        # serves, to the nonce. Anything else is dropped and the login is bound
        # to no target (explicit grants only, landing on the shell).
        bound_next_url, service_name = _service_for_workspace_url(next_url)
        is_target_known = bound_next_url is not None
        bound_next_url = bound_next_url or ""
        nonce = pending_logins.mint(
            is_retry=is_retry, is_target_known=is_target_known, service_name=service_name, next_url=bound_next_url
        )
        # The broker delivers its post-login callback to the dedicated auth
        # origin (the only label serving /_auth/callback), then bounces to
        # ``next`` (the origin the visitor was actually reaching).
        query: dict[str, str] = {
            "machine_domain": workspace_domain,
            "next": bound_next_url,
            "callback_origin": auth_origin,
            "state": nonce,
        }
        if is_confirmed:
            query["confirmed"] = "1"
        if expected_user_id is not None:
            query["expected_user_id"] = expected_user_id
        return Response(status=302, headers={"Location": f"{materials.broker_url}/share/authorize?{urlencode(query)}"})

    def _service_for_workspace_url(url: str) -> tuple[str | None, str | None]:
        """Resolve a return URL to ``(validated_url, service_name)``.

        The authority must already be in its canonical HTTPS form. This keeps
        the hostname used for service binding identical to the URL later sent
        to the browser, rather than letting a Host-style parser and a URL
        parser disagree about userinfo, backslashes, or ports.
        """
        if "\\" in url:
            return None, None
        try:
            parsed = urlsplit(url)
            hostname = parsed.hostname
            port = parsed.port
        except ValueError:
            return None, None
        if parsed.scheme != "https" or not parsed.netloc or hostname is None:
            return None, None
        if parsed.username is not None or parsed.password is not None or port not in (None, 443):
            return None, None
        canonical_authority = hostname if port is None else f"{hostname}:443"
        if parsed.netloc != canonical_authority:
            return None, None
        is_ours, service_name = service_for_host(
            canonical_authority,
            workspace_domain,
            build_label_to_name(get_registered_apps()),
            auth_label,
        )
        return (url, service_name) if is_ours else (None, None)

    def _is_workspace_url(url: str) -> bool:
        validated_url, _service = _service_for_workspace_url(url)
        return validated_url is not None

    def _upgrade_invite(grants: Grants, identity: RequesterIdentity) -> None:
        # An ``emails`` entry is an invitation; once its holder has visited, the
        # grant is rewritten to their user id so a later email change on their
        # account cannot revoke it. Best effort: a failed rewrite leaves the
        # invitation in place, and the next visit tries again.
        if identity.is_owner or not grants.has_email_invite(identity.email):
            return
        try:
            is_upgraded = upgrade_invites_in_file(grants_path, identity.email, identity.user_id)
        except (GrantsError, OSError) as exc:
            log(f"Could not upgrade the invitation for {identity.email} to a user grant: {exc}")
            return
        if is_upgraded:
            log(f"Upgraded the invitation for {identity.email} to a grant for user {identity.user_id}")

    return app


def _describe_target(pending_login: PendingLogin) -> str:
    if not pending_login.is_target_known:
        return "anything on this workspace"
    return f"service {pending_login.service_name}" if pending_login.service_name else "the workspace's auth origin"


def _json_body(payload: dict[str, object]) -> str:
    return json.dumps(payload)
