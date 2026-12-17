"""Test utilities shared across the gateway's test modules."""

import base64
import ipaddress
import json
import os
import select
import socket
import ssl
import subprocess
import tempfile
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from uuid import uuid4
from wsgiref.types import WSGIApplication

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import NoEncryption
from cryptography.hazmat.primitives.serialization import PrivateFormat
from cryptography.hazmat.primitives.serialization import PublicFormat
from cryptography.x509.oid import ExtendedKeyUsageOID
from cryptography.x509.oid import NameOID
from flask import Flask
from share_grants.agent_grants import fingerprint_of_public_key_line
from werkzeug.serving import WSGIRequestHandler
from werkzeug.serving import make_server
from werkzeug.wrappers import Request
from werkzeug.wrappers import Response

from share_gateway.agent_access import AgentAccessPaths
from share_gateway.agent_access import JoinedAgent
from share_gateway.agent_access import join
from share_gateway.agent_access import join_proof_message
from share_gateway.agent_exec import RunRequest
from share_gateway.agent_exec import RunningCommands
from share_gateway.agent_exec import stream_command
from share_gateway.agent_routes import AgentAccessContext
from share_gateway.agent_routes import register_agent_routes
from share_gateway.caddyfile import RegisteredApp
from share_gateway.handoff import JwksCache
from share_gateway.handoff import SingleUseJtiRegistry
from share_gateway.materials import ShareMaterials
from share_gateway.runner import build_agent_admitter
from share_gateway.server import PendingLoginRegistry
from share_gateway.server import UnansweredAddressWaits
from share_gateway.server import build_gateway_app


def origins_that_look_like(origin: str) -> tuple[str, ...]:
    """Origins that are not the https ``origin`` and that a looser comparison than equality would take for it: a
    longer host, a host that ends like it, the other scheme, another port, a trailing dot, another case, and the
    origin a sandboxed page names."""
    scheme, host = origin.split("://", 1)
    return (
        f"{origin}.evil.example",
        f"{scheme}://evil-{host}",
        f"http://{host}",
        f"{origin}:8443",
        f"{origin}.",
        origin.upper(),
        "null",
    )


def set_cookies_by_name(response: Response) -> dict[str, str]:
    """The response's rendered ``Set-Cookie`` headers, keyed by cookie name."""
    return {header.split("=", 1)[0]: header for header in response.headers.getlist("Set-Cookie")}


@contextmanager
def serve_wsgi(
    app: WSGIApplication, request_handler: type[WSGIRequestHandler] | None = None, is_threaded: bool = False
) -> Generator[str, None, None]:
    """Serve ``app`` on a loopback port through ``request_handler`` until the block ends; yields its base URL.

    ``is_threaded`` serves each request on its own thread, as the runner does, which is also what makes the server
    answer in HTTP/1.1 and so send a streamed answer in chunks.
    """
    server = make_server("127.0.0.1", 0, app, threaded=is_threaded, request_handler=request_handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@contextmanager
def serve_json(body: object) -> Generator[str, None, None]:
    """Serve ``body`` as JSON at every path of a loopback server; yields the server's URL."""

    @Request.application
    def app(request: Request) -> Response:
        return Response(json.dumps(body), mimetype="application/json")

    with serve_wsgi(app) as base_url:
        yield f"{base_url}/share/jwks.json"


# The connector's route that answers a share's relay assignment, and its answer to a relay token that names no
# active share.
ASSIGNMENT_PATH = "/shares/assignment"
RELAY_TOKEN_UNRECOGNIZED_ANSWER: tuple[int, object] = (401, {"detail": "Unknown or inactive relay token"})
# The connector's route that signs a share's certificate request.
CERTIFICATE_PATH = "/shares/cert"
# The connector's route that mints a relay (TURN) credential, and its answer to a share that asks too often.
TURN_MINT_PATH = "/turn/ice-servers"
TURN_RATE_LIMITED_ANSWER: tuple[int, object] = (429, {"detail": {"code": "turn_rate_limited", "message": "slow down"}})


def turn_minted_answer(ice_servers: list[object], expires_at: str) -> tuple[int, object]:
    """The connector's answer to a mint: these ICE servers, which stop working at ``expires_at``."""
    return (200, {"ice_servers": ice_servers, "expires_at": expires_at})


class FakeConnector:
    """A stand-in for the connector: answers each path from its script of (status, body) answers, the last of
    which repeats, and 404 for a path with none, recording every request's path and ``Authorization`` in order.

    A request for ``held_path`` is answered only once ``release`` is set, which is how a test keeps a mint in
    flight.
    """

    def __init__(self, answers_by_path: dict[str, list[tuple[int, object]]], held_path: str | None = None) -> None:
        self._answers_by_path = {path: list(answers) for path, answers in answers_by_path.items()}
        self._held_path = held_path
        self._lock = threading.Lock()
        self.requests: list[tuple[str, str]] = []
        self.is_held_request_received = threading.Event()
        self.release = threading.Event()

    def requested_paths(self) -> list[str]:
        with self._lock:
            return [path for path, _authorization in self.requests]

    def application(self, request: Request) -> Response:
        with self._lock:
            self.requests.append((request.path, request.headers.get("Authorization", "")))
            answers = self._answers_by_path.get(request.path, [])
            status, body = (404, {"detail": "no such route"}) if not answers else answers[0]
            if len(answers) > 1:
                answers.pop(0)
        if request.path == self._held_path:
            self.is_held_request_received.set()
            self.release.wait(timeout=30)
        return Response(json.dumps(body), status=status, mimetype="application/json")


@contextmanager
def serve_connector(connector: FakeConnector) -> Generator[str, None, None]:
    """Serve ``connector`` on a loopback port, each request on its own thread; yields its base URL."""
    with serve_wsgi(Request.application(connector.application), is_threaded=True) as base_url:
        yield base_url


def self_signed_dns_certificate(sans: list[str], days_valid: int) -> str:
    """The PEM of a self-signed certificate for ``sans``, valid from now for ``days_valid`` days."""
    cert_pem, _ = self_signed_dns_certificate_and_key(sans, days_valid)
    return cert_pem


def self_signed_dns_certificate_and_key(sans: list[str], days_valid: int) -> tuple[str, str]:
    """(certificate PEM, key PEM) of a self-signed certificate for ``sans``, valid from now for ``days_valid`` days."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=days_valid))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name) for name in sans]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode("utf-8")
    return certificate.public_bytes(Encoding.PEM).decode("utf-8"), key_pem


def self_signed_ip_certificate(ip: str) -> tuple[str, str]:
    """(certificate PEM, key PEM) of a self-signed ``CA:FALSE`` certificate for ``ip``, shaped like a relay's."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "share-relay")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode("utf-8")
    return certificate.public_bytes(Encoding.PEM).decode("utf-8"), key_pem


@contextmanager
def serve_tls(cert_pem: str, key_pem: str) -> Generator[int, None, None]:
    """Complete a TLS handshake with ``cert_pem`` for every connection to a loopback port; yields the port."""
    with tempfile.TemporaryDirectory() as tls_dir:
        cert_path = Path(tls_dir) / "cert.pem"
        key_path = Path(tls_dir) / "key.pem"
        cert_path.write_text(cert_pem)
        key_path.write_text(key_pem)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_path, key_path)
    listener = socket.create_server(("127.0.0.1", 0))
    # A blocked accept() is not woken by close() on Linux, so poll for the stop.
    listener.settimeout(0.1)
    is_serving = threading.Event()
    is_serving.set()

    def serve() -> None:
        while is_serving.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            connection.settimeout(5)
            try:
                with context.wrap_socket(connection, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                connection.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        is_serving.clear()
        thread.join(timeout=5)
        listener.close()


def _git_environ(repo: Path) -> dict[str, str]:
    """A fixed committer identity and a HOME inside the repo, so no user config leaks into the test history."""
    return {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
        "HOME": str(repo),
    }


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, env=_git_environ(repo), check=True, stdout=subprocess.DEVNULL)


def git_output(repo: Path, *args: str) -> str:
    """git's stdout in ``repo``, stripped."""
    return subprocess.run(
        ["git", *args], cwd=repo, env=_git_environ(repo), check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()


def make_workspace_repo(root: Path, primer_template: str, invite_template: str) -> Path:
    """A small committed workspace checkout: two skills and the two visiting-agent reference files."""
    repo = root / "workspace"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    build_app = repo / ".agents" / "skills" / "build-app"
    build_app.mkdir(parents=True)
    (build_app / "SKILL.md").write_text('---\nname: build-app\ndescription: "Build an app, in quotes"\n---\n# Build\n')
    (build_app / "scripts").mkdir()
    (build_app / "scripts" / "run.py").write_text("print('hi')\n")
    notify = repo / ".agents" / "skills" / "notify-user"
    notify.mkdir()
    (notify / "SKILL.md").write_text("---\nname: notify-user\ndescription: Tell the user.\n---\n")
    references = repo / ".agents" / "shared" / "references"
    references.mkdir(parents=True)
    (references / "visiting-agents.md").write_text(primer_template)
    (references / "visiting-agents-invite.md").write_text(invite_template)
    commit_all(repo, "Initial workspace commit")
    return repo


def commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", message)


# The auth origin the gateway's tests join at, when a test has no workspace address of its own.
JOIN_AUDIENCE = "https://auth-test0000.alpha.example.test"


class AgentKeyPair:
    """A visiting agent's Ed25519 key as its helper holds it: the OpenSSH public line it presents at join, and the
    private half it proves it holds."""

    def __init__(self) -> None:
        self._private_key = Ed25519PrivateKey.generate()
        self.public_key_line = (
            self._private_key.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode("ascii")
        )

    def join_proof(self, audience: str, code: str, signed_at: datetime) -> dict[str, object]:
        """The proof the helper sends with a join at ``audience`` with ``code``, signed at ``signed_at``."""
        created_at = int(signed_at.timestamp())
        fingerprint = fingerprint_of_public_key_line(self.public_key_line)
        signature = self._private_key.sign(join_proof_message(audience, code, fingerprint, created_at))
        return {"signature": base64.b64encode(signature).decode("ascii"), "created_at": created_at}


def join_as_agent(paths: AgentAccessPaths, code: str, key: AgentKeyPair, name: str, now: datetime) -> JoinedAgent:
    """Join at ``JOIN_AUDIENCE`` the way the helper does: presenting ``key`` with a proof it signed at ``now``."""
    proof = key.join_proof(JOIN_AUDIENCE, code, now)
    return join(paths, code, key.public_key_line, name, proof, JOIN_AUDIENCE, now)


def build_agent_test_app(
    context: AgentAccessContext,
    apps: list[RegisteredApp],
    share_grants_path: Path,
    workspace_domain: str,
    auth_label: str,
    signing_secret: str,
    chrome_origin: str = "",
) -> Flask:
    """The gateway app with bearer admission and the /_agent/* routes wired to ``context``, as the runner builds it."""
    materials = ShareMaterials(
        workspace_domain=workspace_domain,
        relay_token="tok",
        connector_url=f"https://connector.{workspace_domain}",
        broker_url=f"https://accounts.{workspace_domain}",
        chrome_origin=chrome_origin,
        is_chrome_origin_refused=False,
    )
    app = build_gateway_app(
        materials=materials,
        grants_path=share_grants_path,
        signing_secret=signing_secret,
        jwks_cache=JwksCache(f"https://accounts.{workspace_domain}/share/jwks.json", preloaded_keys_by_kid={}),
        jti_registry=SingleUseJtiRegistry(),
        pending_logins=PendingLoginRegistry(),
        unanswered_waits=UnansweredAddressWaits(),
        auth_label=auth_label,
        get_registered_apps=lambda: apps,
        get_connect_info=lambda is_relay: {"ice_servers": [], "candidates": []},
        launch_mode="",
        admit_agent=build_agent_admitter(context, lambda: list(apps)),
    )
    register_agent_routes(
        app,
        context=context,
        workspace_domain=workspace_domain,
        auth_label=auth_label,
        signing_secret=signing_secret,
        share_grants_path=share_grants_path,
        get_registered_apps=lambda: apps,
        chrome_origin=chrome_origin,
    )
    return app


class ProcessLifeline:
    """A FIFO a command holds open, so a test can wait for every process of that command to be gone.

    The command's shell opens ``path`` for writing on a spare descriptor
    (``exec 3>path``), which everything it starts inherits. The read end
    reports the end of the file only once the last of them has exited, and a
    test waits on that rather than on a timer. Ask only after the command has
    said it opened the FIFO: one no process has opened yet reads as released.
    """

    def __init__(self, directory: Path) -> None:
        self.path = directory / f"lifeline-{uuid4().hex}"
        os.mkfifo(self.path)
        self._reader = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)

    def close(self) -> None:
        os.close(self._reader)

    def holding_command(self) -> list[str]:
        """A shell that opens the FIFO, says ``started``, starts a child that holds the FIFO too, and waits on it."""
        return ["sh", "-c", f"exec 3>{self.path}; echo started; sleep 600 & wait"]

    def is_released_within(self, timeout_seconds: float) -> bool:
        """Whether every process holding the FIFO open exits within ``timeout_seconds``."""
        readable, _writable, _exceptional = select.select([self._reader], [], [], timeout_seconds)
        return bool(readable) and os.read(self._reader, 1) == b""


def run_to_completion(command: list[str], cwd: Path, timeout_seconds: float = 5.0) -> list[dict[str, object]]:
    """Every event of ``command``, run in ``cwd`` to its end."""
    return list(stream_command(RunRequest(command, cwd, timeout_seconds), RunningCommands()))


def start_holding(
    lifeline: ProcessLifeline,
    cwd: Path,
    timeout_seconds: float,
    running: RunningCommands,
    caller: socket.socket | None = None,
) -> Generator[dict[str, object], None, None]:
    """Start ``lifeline``'s holding command, and answer its events from after its first line, which it prints once
    the FIFO is open."""
    events = stream_command(RunRequest(lifeline.holding_command(), cwd, timeout_seconds), running, caller)
    assert next(events) == {"type": "stdout", "data": "started\n"}
    return events
