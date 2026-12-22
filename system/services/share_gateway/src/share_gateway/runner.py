"""Share gateway runner: the supervisord entrypoint that manages the whole share stack.

Watches ``data/.secrets/share.env`` (the share materials Imbue Studio injects)
plus ``data/.state/apps.toml`` (the service registry). While materials are
present it keeps the stack up: TLS key/CSR/cert via the connector, the
rendered Caddyfile, caddy, the gateway Flask server caddy's forward_auth
consults, and ONE frpc process per relay in the workspace's assignment (the
multi-relay design tunnels to every relay of the region). The assignment is
fetched from the connector with the relay token and re-polled, so server-side
fleet changes converge without touching the workspace; the last answer is
cached on disk so restarts work with the connector down. When the materials
disappear (unshare) the children stop, the tunnels drop, and the cookie signing
secret is deleted so every session -- the owner's included -- is invalidated;
key and cert stay on disk for a fast re-share, which mints a fresh secret. The
secret file also records which relay token it was minted under, so a secret
that survived an unshare and re-share the runner was down for is replaced at
start rather than reused (every share carries a new relay token).

A failed bring-up (the connector unreachable, certificate issuance refused, the
workspace's own disk full or read-only) is retried on a fixed backoff schedule
rather than every tick, and a refusal the connector marks as permanent halts
retries until the materials change. A stack that goes down again is one more
failure on that schedule, which starts over only once a stack has stayed up for
a while, and the schedule is recorded on disk before each attempt, so neither a
child that keeps exiting nor a runner that keeps dying asks the connector more
often than the schedule allows. Each outcome is reported in
``data/.state/share_gateway/status.json`` (see ``retry_state``).

The connector answering that it no longer recognizes the share's relay token
(the share was turned off, retired or suspended there while ``share.env``
stayed) is such a failure too, and never a halt: the stack is not started from
the cached assignment, a running one is taken down so that its frpc stops
logging in to the relays, and the connector is asked again on the schedule, so
an answer it gave in error heals without anyone touching the workspace.

The relay credential for the Screen is not part of bringing the stack up: it is
minted when the Screen service asks for relay servers (see ``turn``).

Same watch idiom as the other material-gated services: inotify when available,
10-second mtime polling as the fallback.
"""

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import httpx
from flask import Flask
from inotify_simple import INotify
from inotify_simple import flags as inotify_flags
from share_grants.agent_grants import AGENT_LAST_SEEN_FILE
from share_grants.agent_grants import AgentGrantsError
from share_grants.agent_grants import utc_now as agent_access_now
from werkzeug.serving import BaseWSGIServer
from werkzeug.serving import LISTEN_QUEUE
from werkzeug.serving import make_server

from share_gateway import materials as materials_module
from share_gateway.agent_access import LastSeenStore
from share_gateway.agent_access import default_agent_access_paths
from share_gateway.agent_access import reconcile as reconcile_agent_access
from share_gateway.agent_audit import events_dir_from_environ
from share_gateway.agent_exec import RunningCommands
from share_gateway.agent_orientation import SKILLS_INDEX_CACHE_PATH
from share_gateway.agent_routes import AgentAccessContext
from share_gateway.agent_routes import register_agent_routes
from share_gateway.agent_workspace import read_launch_mode
from share_gateway.agent_workspace import read_workspace_coordinates
from share_gateway.assignment import RelayAssignment
from share_gateway.assignment import RelayTokenUnrecognizedError
from share_gateway.assignment import changed_relay_ids
from share_gateway.assignment import load_assignment
from share_gateway.caddyfile import APPS_TOML_PATH
from share_gateway.caddyfile import RegisteredApp
from share_gateway.caddyfile import RegisteredAppsReader
from share_gateway.caddyfile import build_grantable_service_names
from share_gateway.caddyfile import render_caddyfile
from share_gateway.certs import CertProvisioningError
from share_gateway.certs import ensure_share_certificate
from share_gateway.connect_info import build_connect_info
from share_gateway.frpc_config import SCREEN_MEDIA_LOCAL_PORT
from share_gateway.frpc_config import render_frpc_toml
from share_gateway.handoff import JwksCache
from share_gateway.handoff import SingleUseJtiRegistry
from share_gateway.identity import AgentIdentity
from share_gateway.local_address import primary_address
from share_gateway.log import log as _log
from share_gateway.materials import ShareMaterials
from share_gateway.materials import discard_signing_secret
from share_gateway.materials import load_or_create_auth_label
from share_gateway.materials import load_or_create_signing_secret
from share_gateway.materials import read_share_materials
from share_gateway.materials import record_share_domain
from share_gateway.materials import share_materials_digest
from share_gateway.relay_verification import relay_ids_failing_verification
from share_gateway.request_counts import RequestCountFlusher
from share_gateway.request_counts import RequestCounter
from share_gateway.request_counts import events_path_from_environ as request_counts_events_path
from share_gateway.request_handler import SilentRequestHandler
from share_gateway.retired_agent_keys import DEFAULT_AUTHORIZED_KEYS_PATH
from share_gateway.retired_agent_keys import remove_agent_key_lines
from share_gateway.retry_state import ProvisioningRetryState
from share_gateway.retry_state import STATUS_HALTED
from share_gateway.retry_state import STATUS_RETRYING
from share_gateway.retry_state import STATUS_UP
from share_gateway.retry_state import ShareStackStartError
from share_gateway.retry_state import StartAttempts
from share_gateway.retry_state import read_start_attempts
from share_gateway.retry_state import remove_gateway_status
from share_gateway.retry_state import remove_start_attempts
from share_gateway.retry_state import utc_now
from share_gateway.retry_state import write_gateway_status
from share_gateway.retry_state import write_start_attempts
from share_gateway.server import PendingLoginRegistry
from share_gateway.server import UnansweredAddressWaits
from share_gateway.server import build_gateway_app
from share_gateway.turn import TurnCredentialCache

POLL_INTERVAL_SECONDS = 10
_CADDY_ADMIN_URL = "http://localhost:2019"
_RENEWAL_CHECK_INTERVAL = timedelta(hours=24)
# How often a running stack restamps its "up" status, so a reader can tell a live
# "up" from one a runner wrote before it died with its container (the Imbue Studio
# desktop disbelieves an "up" stamped more than five minutes ago).
STATUS_HEARTBEAT_INTERVAL = timedelta(minutes=1)
# How long a stack must stay up for the retry schedule to start over. Any stack that goes down is one more failed
# attempt on that schedule, so one that cannot stay up (caddy exiting seconds after it started) is rebuilt after the
# schedule's growing waits rather than on every tick, each rebuild asking the connector for the assignment again.
HEALTHY_UPTIME_SECONDS = 300.0


def _try_setup_inotify(paths: list[Path]) -> object | None:
    """Watch the parent directories of every gating file; None when inotify is unavailable.

    Uses inotify_simple (pure Python, Linux only).
    """
    try:
        inotify = INotify()
        for parent in {path.parent for path in paths}:
            parent.mkdir(parents=True, exist_ok=True)
            inotify.add_watch(
                str(parent),
                inotify_flags.MODIFY
                | inotify_flags.CREATE
                | inotify_flags.MOVED_TO
                | inotify_flags.DELETE
                | inotify_flags.MOVED_FROM,
            )
        return inotify
    except OSError:
        return None


def _wait_for_change_inotify(inotify: object, timeout_seconds: float) -> bool:
    if not isinstance(inotify, INotify):
        return False
    try:
        events = inotify.read(timeout=int(timeout_seconds * 1000))
    except OSError:
        return False
    return len(events) > 0


def _stop_child(process: subprocess.Popen[bytes] | None, name: str) -> None:
    if process is None or process.poll() is not None:
        return
    _log(f"Stopping {name}...")
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _start_child(argv: list[str], name: str) -> subprocess.Popen[bytes]:
    _log(f"Starting {name}: {' '.join(argv[:3])}...")
    return subprocess.Popen(argv, stdout=sys.stderr.fileno(), stderr=sys.stderr.fileno())


def _reload_caddy(caddyfile_text: str) -> bool:
    """Push the rendered Caddyfile through caddy's admin API; False when caddy is unreachable."""
    try:
        response = httpx.post(
            f"{_CADDY_ADMIN_URL}/load",
            content=caddyfile_text,
            headers={"Content-Type": "text/caddyfile"},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        _log(f"caddy admin reload failed: {exc}")
        return False
    if response.status_code >= 400:
        _log(f"caddy admin reload rejected ({response.status_code}): {response.text[:300]}")
        return False
    return True


def _reload_frpc(config_path: Path) -> bool:
    """Hot-reload one frpc's proxies from its on-disk config via its admin API; False on failure."""
    try:
        result = subprocess.run(
            ["frpc", "reload", "-c", str(config_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _log(f"frpc reload failed: {exc}")
        return False
    if result.returncode != 0:
        _log(f"frpc reload rejected ({result.returncode}): {result.stdout.decode(errors='replace')[:300]}")
        return False
    return True


class ShareStack:
    """The running pieces of one active share: gateway server, caddy, one frpc per assigned relay, the relay
    credential brokered for the Screen, and the commands visiting agents have in flight."""

    def __init__(
        self,
        materials: ShareMaterials,
        auth_label: str,
        assignment: RelayAssignment,
        turn: TurnCredentialCache,
        gateway_port: int = materials_module.GATEWAY_PORT,
    ) -> None:
        self.materials = materials
        self.auth_label = auth_label
        self.assignment = assignment
        # Where the gateway's HTTP service listens and caddy's forward_auth asks; another one only in tests.
        self.gateway_port = gateway_port
        # The share's, not this stack's: the runner hands the same one to every stack it builds for the share.
        self.turn = turn
        self.started_at = time.monotonic()
        # Whether the stack has stayed up for HEALTHY_UPTIME_SECONDS, which is when the retry schedule starts over.
        self.is_start_confirmed = False
        # One reader for every part of the stack, so caddy, the relays and the gateway keep the same last good read.
        self.registry = RegisteredAppsReader(APPS_TOML_PATH)
        self.gateway_server: BaseWSGIServer | None = None
        self.running_commands: RunningCommands | None = None
        self.request_count_flusher: RequestCountFlusher | None = None
        self.caddy_process: subprocess.Popen[bytes] | None = None
        self.frpc_process_by_relay_id: dict[str, subprocess.Popen[bytes]] = {}
        self.frpc_config_text_by_relay_id: dict[str, str] = {}
        # Admin ports are sticky per relay for the stack's lifetime, so a relay
        # that survives an assignment change keeps the admin port its frpc runs on.
        self.admin_port_by_relay_id: dict[str, int] = {}
        self.last_caddyfile_text = ""
        self.last_assignment_fetch = time.monotonic()
        self.last_renewal_check = datetime.now(timezone.utc)
        self.last_status_heartbeat = datetime.now(timezone.utc)
        # Probed on the assignment's poll interval, the first time on the first tick.
        self.last_relay_verification: float | None = None
        self.relay_ids_failing_verification: tuple[str, ...] = ()

    def render_current_caddyfile(self) -> str:
        return render_caddyfile(
            workspace_domain=self.materials.workspace_domain,
            apps=self.registry.apps(),
            auth_label=self.auth_label,
            tls_cert_path=materials_module.TLS_CERT_FILE.resolve(),
            tls_key_path=materials_module.TLS_KEY_FILE.resolve(),
            https_port=materials_module.CADDY_HTTPS_PORT,
            gateway_port=self.gateway_port,
            chrome_origin=self.materials.chrome_origin,
            access_log_path=materials_module.ACCESS_LOG_PATH.resolve(),
        )

    def admin_port_for(self, relay_id: str) -> int:
        existing = self.admin_port_by_relay_id.get(relay_id)
        if existing is not None:
            return existing
        used = set(self.admin_port_by_relay_id.values())
        candidate = materials_module.FRPC_ADMIN_PORT_BASE
        while candidate in used:
            candidate += 1
        self.admin_port_by_relay_id[relay_id] = candidate
        return candidate

    def render_frpc_config_for(self, relay_id: str) -> str:
        relay_host, relay_port = self.assignment.endpoint_by_relay_id[relay_id]
        return render_frpc_toml(
            relay_host=relay_host,
            relay_port=relay_port,
            relay_token=self.materials.relay_token,
            workspace_domain=self.materials.workspace_domain,
            service_labels=[app.label for app in self.registry.apps()],
            auth_label=self.auth_label,
            local_https_port=materials_module.CADDY_HTTPS_PORT,
            admin_port=self.admin_port_for(relay_id),
            trusted_cert_path=materials_module.relay_tls_cert_path(relay_id).resolve(),
            media_port=self.assignment.media_port,
            local_media_address=self._media_proxy_address(),
            local_media_port=SCREEN_MEDIA_LOCAL_PORT,
        )

    def _media_proxy_address(self) -> str | None:
        if self.assignment.media_port is None:
            return None
        address = primary_address()
        if address is None:
            _log("No routable address for the screen-media proxy; the relay media path is not offered")
        return address

    def connect_info(self, is_relay: bool) -> dict[str, object]:
        """The loopback ``GET /connect-info`` answer for the Screen service: the current assignment's candidates,
        and for a relay request the relay credential, which is minted for it when none is held."""
        ice_servers = self.turn.ice_servers_for_relay() if is_relay else []
        return build_connect_info(self.assignment, ice_servers, SCREEN_MEDIA_LOCAL_PORT)


def _start_frpc_for_relay(stack: ShareStack, relay_id: str) -> None:
    materials_module.relay_tls_cert_path(relay_id).write_text(stack.assignment.tls_cert_pem_by_relay_id[relay_id])
    config_text = stack.render_frpc_config_for(relay_id)
    config_path = materials_module.frpc_config_path(relay_id)
    config_path.write_text(config_text)
    stack.frpc_config_text_by_relay_id[relay_id] = config_text
    stack.frpc_process_by_relay_id[relay_id] = _start_child(["frpc", "-c", str(config_path)], f"frpc[{relay_id}]")


def _converge_frpc_processes(stack: ShareStack, previous_assignment: RelayAssignment | None) -> None:
    """Start frpc for newly assigned relays, stop it for relays that left, and restart it where a relay changed."""
    assigned = set(stack.assignment.endpoint_by_relay_id)
    for removed_relay_id in sorted(set(stack.frpc_process_by_relay_id) - assigned):
        _stop_child(stack.frpc_process_by_relay_id.pop(removed_relay_id), f"frpc[{removed_relay_id}]")
        stack.frpc_config_text_by_relay_id.pop(removed_relay_id, None)
        stack.admin_port_by_relay_id.pop(removed_relay_id, None)
        _log(f"Relay {removed_relay_id} left the assignment; its tunnel is down")
    if previous_assignment is not None:
        for changed_relay_id in changed_relay_ids(previous_assignment, stack.assignment):
            if changed_relay_id in stack.frpc_process_by_relay_id:
                _stop_child(stack.frpc_process_by_relay_id.pop(changed_relay_id), f"frpc[{changed_relay_id}]")
                _log(f"Relay {changed_relay_id}'s endpoint or certificate changed; restarting its tunnel")
    for added_relay_id in sorted(assigned - set(stack.frpc_process_by_relay_id)):
        _start_frpc_for_relay(stack, added_relay_id)


class RunnerState:
    """What the watch loop carries from one pass to the next."""

    def __init__(self, gateway_port: int = materials_module.GATEWAY_PORT) -> None:
        self.gateway_port = gateway_port
        self.stack: ShareStack | None = None
        self.retry_state = ProvisioningRetryState()
        # The materials the retry schedule applies to: a changed share.env (a
        # re-share, a rotated token) is a fresh start and forgets earlier failures.
        self.retried_materials: ShareMaterials | None = None
        # The relay credential of the share being served, kept across rebuilds of its stack.
        self.turn: TurnCredentialCache | None = None


def _turn_cache_for(materials: ShareMaterials, held: TurnCredentialCache | None) -> TurnCredentialCache:
    """The share's relay credential cache: the one already held while the connector and the relay token are the
    same, so a rebuilt stack keeps the credential and the wait after a refusal; a new one for another share."""
    if held is not None and held.is_for(materials.connector_url, materials.relay_token):
        return held
    return TurnCredentialCache(materials.connector_url, materials.relay_token)


def _start_stack(
    materials: ShareMaterials, turn: TurnCredentialCache, attempt_number: int, gateway_port: int
) -> ShareStack:
    """Provision (cert + relay assignment) and start (gateway thread, caddy, per-relay frpc) one share's stack.

    Raises :class:`ShareStackStartError` when a connector-dependent step fails, or when the workspace's own disk
    or ports refuse a step (a full or read-only disk, a port still taken); the caller schedules the retry.
    """
    try:
        return _provision_and_launch_stack(materials, turn, attempt_number, gateway_port)
    except OSError as exc:
        raise ShareStackStartError(
            f"the workspace itself refused a step of bringing the stack up: {exc}",
            is_retryable=True,
            retry_after_seconds=None,
        ) from exc


def _provision_and_launch_stack(
    materials: ShareMaterials, turn: TurnCredentialCache, attempt_number: int, gateway_port: int
) -> ShareStack:
    # Before the connector is asked for anything: an attempt the state directory cannot record is not made, so a
    # full or read-only disk costs the connector nothing, and the record is what a restarted runner resumes from.
    write_start_attempts(
        materials_module.START_ATTEMPTS_FILE,
        StartAttempts(
            materials_digest=share_materials_digest(materials), attempt_count=attempt_number, attempted_at=utc_now()
        ),
    )
    try:
        ensure_share_certificate(
            key_path=materials_module.TLS_KEY_FILE,
            cert_path=materials_module.TLS_CERT_FILE,
            workspace_domain=materials.workspace_domain,
            connector_url=materials.connector_url,
            relay_token=materials.relay_token,
        )
    except CertProvisioningError as exc:
        raise ShareStackStartError(
            f"certificate provisioning failed: {exc}",
            is_retryable=exc.is_retryable,
            retry_after_seconds=exc.retry_after_seconds,
            is_support_needed=exc.is_support_needed,
        ) from exc

    try:
        assignment = load_assignment(
            materials.connector_url, materials.relay_token, materials_module.ASSIGNMENT_CACHE_PATH
        )
    except RelayTokenUnrecognizedError as exc:
        # Retried on the schedule and never halted: an answer the connector gave in error must not end the share.
        raise ShareStackStartError(str(exc), is_retryable=True, retry_after_seconds=None) from exc
    if assignment is None:
        raise ShareStackStartError("no relay assignment available yet", is_retryable=True, retry_after_seconds=None)
    if not assignment.endpoint_by_relay_id:
        raise ShareStackStartError(
            "no relay has a certificate to pin yet", is_retryable=True, retry_after_seconds=None
        )

    auth_label = load_or_create_auth_label(materials_module.AUTH_LABEL_FILE)
    stack = ShareStack(materials, auth_label, assignment, turn, gateway_port)
    signing_secret = load_or_create_signing_secret(materials_module.SIGNING_SECRET_FILE, materials.relay_token)
    agent_access = _build_agent_access_context(materials.workspace_domain)
    stack.running_commands = agent_access.running_commands
    request_counter = RequestCounter(request_counts_events_path(os.environ))
    jwks_cache = JwksCache(f"{materials.broker_url}/share/jwks.json")
    threading.Thread(target=jwks_cache.warm, name="share-gateway-jwks-warm", daemon=True).start()
    app = build_gateway_app(
        materials=materials,
        grants_path=materials_module.GRANTS_FILE,
        signing_secret=signing_secret,
        jwks_cache=jwks_cache,
        jti_registry=SingleUseJtiRegistry(),
        pending_logins=PendingLoginRegistry(),
        unanswered_waits=UnansweredAddressWaits(),
        auth_label=auth_label,
        get_registered_apps=stack.registry.read,
        get_connect_info=stack.connect_info,
        launch_mode=read_launch_mode(os.environ),
        admit_agent=build_agent_admitter(agent_access, stack.registry.apps),
        request_counter=request_counter,
    )
    register_agent_routes(
        app,
        context=agent_access,
        workspace_domain=materials.workspace_domain,
        auth_label=auth_label,
        signing_secret=signing_secret,
        share_grants_path=materials_module.GRANTS_FILE,
        get_registered_apps=stack.registry.apps,
        chrome_origin=materials.chrome_origin,
    )
    # Written before anything is started, so a disk that refuses it leaves nothing running to take down.
    materials_module.STATE_DIR.mkdir(parents=True, exist_ok=True)
    stack.last_caddyfile_text = stack.render_current_caddyfile()
    materials_module.CADDYFILE_PATH.write_text(stack.last_caddyfile_text)

    try:
        _launch_stack(stack, app, request_counter)
    except OSError:
        _stop_stack(stack)
        raise
    _log(
        f"Share stack up for {materials.workspace_domain} "
        f"(tunnels: {', '.join(sorted(stack.assignment.endpoint_by_relay_id)) or 'none'})"
    )
    return stack


def _bind_gateway_listener(port: int) -> socket.socket:
    """A loopback socket listening on ``port`` for the gateway's HTTP service; raises OSError when it is taken."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(LISTEN_QUEUE)
    except OSError:
        listener.close()
        raise
    return listener


def _launch_stack(stack: ShareStack, app: Flask, request_counter: RequestCounter) -> None:
    """Start the gateway thread, caddy and one frpc per relay. Each piece is recorded on the stack only once it
    runs, so a stack this raises OSError out of can be stopped as it stands."""
    request_count_flusher = RequestCountFlusher(request_counter)
    request_count_flusher.start()
    stack.request_count_flusher = request_count_flusher
    # Bound here rather than by make_server, which answers a bind failure with sys.exit(1), not an exception. Given
    # a descriptor it duplicates it and skips its own bind, so this handle closes once the server has its own.
    with _bind_gateway_listener(stack.gateway_port) as listener:
        gateway_server = make_server(
            "127.0.0.1",
            stack.gateway_port,
            app,
            threaded=True,
            request_handler=SilentRequestHandler,
            fd=listener.fileno(),
        )
    threading.Thread(target=gateway_server.serve_forever, name="share-gateway-http", daemon=True).start()
    stack.gateway_server = gateway_server
    stack.caddy_process = _start_child(
        ["caddy", "run", "--config", str(materials_module.CADDYFILE_PATH), "--adapter", "caddyfile"], "caddy"
    )
    _converge_frpc_processes(stack, None)


def _try_start_stack(state: RunnerState, materials: ShareMaterials) -> None:
    """One bring-up attempt: on failure, schedule the retry and report it in the status file.

    The retry schedule does not start over here: a stack that comes up counts as started only once it has stayed
    up (``_confirm_start_if_healthy``).
    """
    state.turn = _turn_cache_for(materials, state.turn)
    try:
        state.stack = _start_stack(
            materials,
            state.turn,
            attempt_number=state.retry_state.failed_attempt_count + 1,
            gateway_port=state.gateway_port,
        )
    except ShareStackStartError as exc:
        _report_failed_attempt(materials, state.retry_state, exc)
        return
    _write_up_status(materials.workspace_domain, utc_now(), failing_relay_ids=())


def _report_failed_attempt(
    materials: ShareMaterials, retry_state: ProvisioningRetryState, error: ShareStackStartError
) -> None:
    """Count one failed attempt (a stack that did not come up, or one that did not stay up), schedule the next,
    and report both in the status file."""
    delay = retry_state.record_failure(error, time.monotonic())
    if delay is None:
        _log(f"{error}; not retrying until the share materials change")
        state = STATUS_HALTED
    else:
        _log(f"{error}; retrying in {delay}s (attempt {retry_state.failed_attempt_count})")
        state = STATUS_RETRYING
    _write_status_or_log(
        state=state,
        workspace_domain=materials.workspace_domain,
        failed_attempt_count=retry_state.failed_attempt_count,
        last_error=str(error),
        is_support_needed=error.is_support_needed,
        next_retry_in_seconds=delay,
        now=utc_now(),
    )


def _write_status_or_log(
    state: str,
    workspace_domain: str,
    failed_attempt_count: int,
    last_error: str,
    is_support_needed: bool,
    next_retry_in_seconds: int | None,
    now: datetime,
) -> None:
    """Write the status document. A disk that refuses it is logged and never stops the runner, and the document
    it would have replaced is removed where the disk still allows that, since it no longer says what is true."""
    try:
        write_gateway_status(
            materials_module.GATEWAY_STATUS_FILE,
            state=state,
            workspace_domain=workspace_domain,
            failed_attempt_count=failed_attempt_count,
            last_error=last_error,
            is_support_needed=is_support_needed,
            next_retry_in_seconds=next_retry_in_seconds,
            now=now,
        )
    except OSError as exc:
        _log(f"Could not write the gateway status ({state}) to {materials_module.GATEWAY_STATUS_FILE}: {exc}")
        _remove_gateway_status_or_log()


def _remove_gateway_status_or_log() -> None:
    try:
        remove_gateway_status(materials_module.GATEWAY_STATUS_FILE)
    except OSError as exc:
        _log(f"Could not remove the gateway status {materials_module.GATEWAY_STATUS_FILE}: {exc}")


def _remove_start_attempts_or_log() -> None:
    try:
        remove_start_attempts(materials_module.START_ATTEMPTS_FILE)
    except OSError as exc:
        _log(f"Could not remove the start attempts record {materials_module.START_ATTEMPTS_FILE}: {exc}")


def _write_up_status(workspace_domain: str, now: datetime, failing_relay_ids: tuple[str, ...]) -> None:
    """Write the "up" status document, stamped ``now``; the heartbeat rewrites this same document.

    The stack is up even while a relay fails verification (its frpc keeps
    retrying and logs in once the relay presents its pinned certificate), so
    such a relay is reported as the status's error rather than as a state.
    """
    is_relay_failing = len(failing_relay_ids) > 0
    _write_status_or_log(
        state=STATUS_UP,
        workspace_domain=workspace_domain,
        failed_attempt_count=0,
        last_error=(
            f"relay {', '.join(failing_relay_ids)} presented a certificate other than the one pinned "
            "for it, so its tunnel stays down"
            if is_relay_failing
            else ""
        ),
        is_support_needed=is_relay_failing,
        next_retry_in_seconds=None,
        now=now,
    )


def _stop_stack(stack: ShareStack | None) -> None:
    if stack is None:
        return
    for relay_id, frpc_process in sorted(stack.frpc_process_by_relay_id.items()):
        _stop_child(frpc_process, f"frpc[{relay_id}]")
    stack.frpc_process_by_relay_id.clear()
    _stop_child(stack.caddy_process, "caddy")
    if stack.gateway_server is not None:
        stack.gateway_server.shutdown()
        # Frees the port now, for a stack that is rebuilt while this one is still referenced.
        stack.gateway_server.server_close()
    # A command runs in a process group of its own, so stopping this service does not reach it, and once the
    # gateway is gone nothing would enforce its timeout.
    if stack.running_commands is not None:
        stack.running_commands.kill_all()
    if stack.request_count_flusher is not None:
        stack.request_count_flusher.stop()
    _log("Share stack stopped")


def _restart_dead_frpc_processes(stack: ShareStack) -> None:
    """Start any assigned relay's frpc that is not running (it died, or the disk refused its files when it was
    last started) -- alone, so surviving tunnels stay up. One the disk refuses again is left for the next tick."""
    for relay_id in sorted(stack.assignment.endpoint_by_relay_id):
        frpc_process = stack.frpc_process_by_relay_id.get(relay_id)
        if frpc_process is not None:
            if frpc_process.poll() is None:
                continue
            _log(f"frpc[{relay_id}] exited with {frpc_process.returncode}; restarting it")
        try:
            _start_frpc_for_relay(stack, relay_id)
        except OSError as exc:
            _log(f"Could not start frpc[{relay_id}]: {exc}")


def _repoll_assignment(stack: ShareStack) -> str | None:
    """Re-fetch the relay assignment on its poll interval and converge the frpc set on changes.

    Returns why the stack has to come down when the connector no longer recognizes the share's relay token, and
    None otherwise. A poll that brought no answer changes nothing.
    """
    if time.monotonic() - stack.last_assignment_fetch < stack.assignment.poll_seconds:
        return None
    stack.last_assignment_fetch = time.monotonic()
    try:
        refreshed = load_assignment(
            stack.materials.connector_url, stack.materials.relay_token, materials_module.ASSIGNMENT_CACHE_PATH
        )
    except RelayTokenUnrecognizedError as exc:
        return str(exc)
    if refreshed is None or refreshed == stack.assignment:
        return None
    _log(f"Relay assignment changed; converging tunnels to {sorted(refreshed.endpoint_by_relay_id)}")
    previous_assignment = stack.assignment
    stack.assignment = refreshed
    # The last verdict was about the old pins and relays.
    stack.last_relay_verification = None
    try:
        _converge_frpc_processes(stack, previous_assignment)
    except OSError as exc:
        _log(f"Could not start a tunnel of the changed assignment (the next tick tries again): {exc}")
    return None


def _verify_relays_if_due(stack: ShareStack) -> None:
    """On the assignment's poll interval, check each relay presents its pinned certificate; report a change."""
    now = time.monotonic()
    if (
        stack.last_relay_verification is not None
        and now - stack.last_relay_verification < stack.assignment.poll_seconds
    ):
        return
    stack.last_relay_verification = now
    failing = relay_ids_failing_verification(stack.assignment)
    if failing == stack.relay_ids_failing_verification:
        return
    stack.relay_ids_failing_verification = failing
    if failing:
        _log(f"Relay {', '.join(failing)} presented a certificate other than the one pinned for it")
    else:
        _log("No relay presents a certificate other than the one pinned for it any more")
    _write_up_status(stack.materials.workspace_domain, utc_now(), failing)


def _is_status_heartbeat_due(last_status_heartbeat: datetime, now: datetime) -> bool:
    return now - last_status_heartbeat >= STATUS_HEARTBEAT_INTERVAL


def _heartbeat_gateway_status(stack: ShareStack, now: datetime) -> None:
    """Rewrite the "up" status with a fresh stamp once per heartbeat interval."""
    if not _is_status_heartbeat_due(stack.last_status_heartbeat, now):
        return
    stack.last_status_heartbeat = now
    _write_up_status(stack.materials.workspace_domain, now, stack.relay_ids_failing_verification)


def _try_write_text(path: Path, text: str) -> bool:
    """Write one of a running stack's files; False (logged) when the workspace's own disk refuses it."""
    try:
        path.write_text(text)
    except OSError as exc:
        _log(f"Could not write {path}: {exc}")
        return False
    return True


def _renew_certificate(stack: ShareStack) -> bool:
    """Renew the share's certificate when it is due; True when the one on disk changed."""
    cert_before = materials_module.TLS_CERT_FILE.read_text() if materials_module.TLS_CERT_FILE.exists() else ""
    ensure_share_certificate(
        key_path=materials_module.TLS_KEY_FILE,
        cert_path=materials_module.TLS_CERT_FILE,
        workspace_domain=stack.materials.workspace_domain,
        connector_url=stack.materials.connector_url,
        relay_token=stack.materials.relay_token,
    )
    return materials_module.TLS_CERT_FILE.read_text() != cert_before


def _tick_running_stack(stack: ShareStack) -> str | None:
    """Periodic upkeep for a running stack: restart dead children, re-render configs, restamp the status, renew
    the cert. Returns why the stack had to be taken down, or None while it stays up.

    A step the workspace's own disk refuses is logged and left for a later tick, so a full disk never takes a
    serving stack down.
    """
    if stack.caddy_process is not None and stack.caddy_process.poll() is not None:
        down_reason = f"caddy exited with {stack.caddy_process.returncode}"
        _log(f"{down_reason}; taking the stack down")
        _stop_stack(stack)
        return down_reason
    _restart_dead_frpc_processes(stack)
    relay_token_down_reason = _repoll_assignment(stack)
    if relay_token_down_reason is not None:
        # Each frpc of a share the connector refuses logs in to its relay again every 10 seconds until it is stopped.
        _log(f"{relay_token_down_reason}; taking the stack down")
        _stop_stack(stack)
        return relay_token_down_reason
    if not stack.assignment.endpoint_by_relay_id:
        _log("No relay has a certificate to pin any more; taking the stack down")
        _stop_stack(stack)
        return "no relay has a certificate to pin any more"
    _verify_relays_if_due(stack)

    current_caddyfile = stack.render_current_caddyfile()
    if current_caddyfile != stack.last_caddyfile_text:
        # caddy takes the new routes over its admin API; the file is what it starts from, and every start writes it.
        _try_write_text(materials_module.CADDYFILE_PATH, current_caddyfile)
        if _reload_caddy(current_caddyfile):
            stack.last_caddyfile_text = current_caddyfile
            _log("Reloaded caddy for a service-registry change")

    # A service registered while shared needs its label claimed on EVERY
    # relay, and a media port the assignment gained needs its proxy; hot-reload
    # each frpc (admin API) so the new claim lands without dropping existing
    # viewers' tunnels.
    for relay_id in sorted(stack.frpc_process_by_relay_id):
        current_frpc_config = stack.render_frpc_config_for(relay_id)
        if current_frpc_config != stack.frpc_config_text_by_relay_id.get(relay_id):
            config_path = materials_module.frpc_config_path(relay_id)
            if _try_write_text(config_path, current_frpc_config) and _reload_frpc(config_path):
                stack.frpc_config_text_by_relay_id[relay_id] = current_frpc_config
                _log(f"Reloaded frpc[{relay_id}] for a service-registry change")

    now = datetime.now(timezone.utc)
    _heartbeat_gateway_status(stack, now)
    if now - stack.last_renewal_check >= _RENEWAL_CHECK_INTERVAL:
        stack.last_renewal_check = now
        try:
            is_renewed = _renew_certificate(stack)
        except (CertProvisioningError, OSError) as exc:
            _log(f"certificate renewal check failed (will retry tomorrow): {exc}")
        else:
            if is_renewed:
                _reload_caddy(stack.last_caddyfile_text)
                _log("Renewed the share certificate and reloaded caddy")
    return None


def _build_agent_access_context(workspace_domain: str) -> AgentAccessContext:
    paths = default_agent_access_paths(events_dir_from_environ(os.environ))
    coordinates = read_workspace_coordinates(os.environ, fallback_display_name=workspace_domain.split(".", 1)[0])
    return AgentAccessContext(
        paths=paths,
        coordinates=coordinates,
        repo_root=Path.cwd(),
        environ=os.environ,
        last_seen=LastSeenStore(AGENT_LAST_SEEN_FILE),
        skills_cache_path=SKILLS_INDEX_CACHE_PATH,
        now=agent_access_now,
    )


def build_agent_admitter(
    context: AgentAccessContext, get_registered_apps: Callable[[], list[RegisteredApp]]
) -> Callable[[str, str | None], AgentIdentity | None]:
    """The gateway's bearer check: the token's grant must exist, be unexpired, and admit the named service."""

    def admit(token: str, service_name: str | None) -> AgentIdentity | None:
        try:
            grant = context.grant_for_token(token)
        except AgentGrantsError as exc:
            _log(f"Agent access is misconfigured; refusing every bearer request: {exc}")
            return None
        if grant is None:
            return None
        grantable = sorted(build_grantable_service_names(get_registered_apps()))
        if not grant.admits_service(service_name, grantable):
            return None
        context.last_seen.touch(grant.agent_id, context.now(), time.monotonic())
        return AgentIdentity(agent_id=grant.agent_id, agent_name=grant.name, granter=grant.granter)

    return admit


def _reconcile_agent_access_at_start() -> None:
    """Prune expired grants and invites."""
    paths = default_agent_access_paths(events_dir_from_environ(os.environ))
    try:
        if reconcile_agent_access(paths, agent_access_now()):
            _log("Pruned the expired visiting-agent grants and invites")
    except (AgentGrantsError, OSError) as exc:
        _log(f"Could not reconcile the visiting-agent grants: {exc}")


# CLEANUP: remove with ``share_gateway.retired_agent_keys``.
def _remove_retired_agent_key_lines_at_start() -> None:
    try:
        if remove_agent_key_lines(DEFAULT_AUTHORIZED_KEYS_PATH):
            _log("Removed the visiting agents' lines from authorized_keys")
    except (OSError, UnicodeError) as exc:
        _log(f"Could not remove the visiting agents' lines from authorized_keys: {exc}")


def _resume_recorded_attempts(materials: ShareMaterials, retry_state: ProvisioningRetryState) -> None:
    """Take up the retry schedule an earlier runner left for this share: it ended (it was killed, it crashed)
    after attempts that never led to a stack that stayed up, so the next attempt waits out the schedule's delay
    for them. A connector ``Retry-After`` or a halt of that runner is not carried over."""
    recorded = read_start_attempts(materials_module.START_ATTEMPTS_FILE)
    if recorded is None or recorded.materials_digest != share_materials_digest(materials):
        return
    now = utc_now()
    wait_seconds = retry_state.resume(
        recorded.attempt_count, (now - recorded.attempted_at).total_seconds(), time.monotonic()
    )
    if wait_seconds == 0:
        return
    last_error = "the gateway restarted before the share stack had stayed up"
    _log(f"{last_error} (attempt {recorded.attempt_count}); retrying in {wait_seconds}s")
    _write_status_or_log(
        state=STATUS_RETRYING,
        workspace_domain=materials.workspace_domain,
        failed_attempt_count=recorded.attempt_count,
        last_error=last_error,
        is_support_needed=False,
        next_retry_in_seconds=wait_seconds,
        now=now,
    )


def _adopt_materials(state: RunnerState, materials: ShareMaterials) -> None:
    """Materials this runner has not seen: a new share, a changed one, or the one it finds as it starts."""
    state.retry_state.reset()
    state.retried_materials = materials
    # Only the shell's share links depend on the record, so the share comes up without it.
    try:
        record_share_domain(materials_module.SHARE_DOMAIN_FILE, materials.workspace_domain)
    except OSError as exc:
        _log(f"Could not record the share domain in {materials_module.SHARE_DOMAIN_FILE}: {exc}")
    if materials.is_chrome_origin_refused:
        _log(
            f"{materials_module.MATERIALS_FILE} names a SHARE_CHROME_ORIGIN that is not a plain http(s) "
            "origin; the share runs with no web client access"
        )
    _resume_recorded_attempts(materials, state.retry_state)


def _settle_unshared(state: RunnerState) -> None:
    """No share materials: take a running stack down, forget the share's relay credential, and remove its status,
    its recorded attempts and its session signing secret.

    Run on every unshared pass, so an unshare that happened while the stack was still failing to come up leaves
    no stale status behind, and a secret the last unshare left behind (the runner was not up to see the
    materials go) does not sign the next share, where every cookie it signed would open that one too.
    """
    if state.stack is not None:
        _log("Share materials removed; tearing the stack down")
        _stop_stack(state.stack)
        state.stack = None
    state.retried_materials = None
    state.turn = None
    _remove_gateway_status_or_log()
    _remove_start_attempts_or_log()
    try:
        is_secret_discarded = discard_signing_secret(materials_module.SIGNING_SECRET_FILE)
    except OSError as exc:
        _log(f"Could not discard the session signing secret (the next pass tries again): {exc}")
        return
    if is_secret_discarded:
        _log("Discarded the session signing secret; every session it signed is now invalid")


def _confirm_start_if_healthy(stack: ShareStack, retry_state: ProvisioningRetryState) -> None:
    """Once a stack has stayed up for HEALTHY_UPTIME_SECONDS its start has worked: the retry schedule starts over."""
    if stack.is_start_confirmed or time.monotonic() - stack.started_at < HEALTHY_UPTIME_SECONDS:
        return
    stack.is_start_confirmed = True
    retry_state.reset()
    _remove_start_attempts_or_log()


def _run_one_pass(state: RunnerState, materials: ShareMaterials | None) -> None:
    """One pass of the watch loop: bring the stack to what the share materials on disk ask for."""
    if materials is None:
        _settle_unshared(state)
        return
    if materials != state.retried_materials:
        _adopt_materials(state, materials)
    if state.stack is not None and materials != state.stack.materials:
        _log("Share materials changed; restarting the stack")
        _stop_stack(state.stack)
        state.stack = None
    if state.stack is None:
        if state.retry_state.is_attempt_due(time.monotonic()):
            _try_start_stack(state, materials)
        return
    down_reason = _tick_running_stack(state.stack)
    if down_reason is None:
        _confirm_start_if_healthy(state.stack, state.retry_state)
        return
    uptime_seconds = int(time.monotonic() - state.stack.started_at)
    state.stack = None
    _report_failed_attempt(
        materials,
        state.retry_state,
        ShareStackStartError(
            f"{down_reason}, {uptime_seconds}s after the stack came up", is_retryable=True, retry_after_seconds=None
        ),
    )


def main() -> None:
    _log(f"Watching {materials_module.MATERIALS_FILE} for share materials")
    try:
        materials_module.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _log(f"Could not create {materials_module.SECRETS_DIR}: {exc}")
    _reconcile_agent_access_at_start()
    _remove_retired_agent_key_lines_at_start()

    inotify_fd = _try_setup_inotify([materials_module.MATERIALS_FILE, APPS_TOML_PATH])
    state = RunnerState()

    def _handle_signal(signum: int, frame: object) -> None:
        _stop_stack(state.stack)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    while True:
        _run_one_pass(state, read_share_materials(materials_module.MATERIALS_FILE))

        if inotify_fd is not None:
            _wait_for_change_inotify(inotify_fd, POLL_INTERVAL_SECONDS)
        else:
            time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
