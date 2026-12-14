"""Share materials: the per-share files Imbue Studio injects and the gateway's own state.

``data/.secrets/share.env`` is the gating material -- the gateway (and its
caddy + frpc children) run only while it is present and parseable. It is
written by the Imbue Studio desktop app at share-enable and removed at unshare.
``data/.secrets/share_grants.toml`` (who may visit) lives next to it, and the
TLS key/cert persist under ``data/.secrets/`` so a re-share skips
reprovisioning. The session-cookie signing secret does not: unsharing deletes
it, so every session dies with the share, and the secret file also records the
SHA-256 of the relay token it was minted under, so a secret that outlived an
unshare the runner never saw is still replaced when the next share (which
always carries a new relay token) starts.
"""

import hashlib
import json
import os
import re
import secrets
from pathlib import Path

SECRETS_DIR = Path("data/.secrets")
MATERIALS_FILE = SECRETS_DIR / "share.env"
GRANTS_FILE = SECRETS_DIR / "share_grants.toml"
SIGNING_SECRET_FILE = SECRETS_DIR / "share_gateway_signing_key"
AUTH_LABEL_FILE = SECRETS_DIR / "share_auth_label"
TLS_DIR = SECRETS_DIR / "share_tls"
TLS_KEY_FILE = TLS_DIR / "key.pem"
TLS_CERT_FILE = TLS_DIR / "cert.pem"

# The dedicated auth-origin label is ``auth-<rand>``; the same 8-char
# lowercase base36 suffix scheme service labels use (see forward_port.py).
_AUTH_LABEL_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_AUTH_LABEL_RANDOM_LENGTH = 8

STATE_DIR = Path("data/.state/share_gateway")
CADDYFILE_PATH = STATE_DIR / "Caddyfile"
# caddy's per-request access log (caddyfile.py): the owner's record of every request the share served.
ACCESS_LOG_PATH = STATE_DIR / "access.log"
# One frpc config per assigned relay lives at frpc-<relay_id>.toml under
# STATE_DIR (see frpc_config_path); the workspace tunnels to EVERY relay of
# its region. The last-fetched relay assignment is cached so a container
# restart brings the tunnels up without the connector.
ASSIGNMENT_CACHE_PATH = STATE_DIR / "assignment.json"
# The domain the workspace was last shared under. Unlike everything else here it outlives an unshare: an address the
# workspace handed out under it (an agent's link to an app) still routes to the app after sharing is turned off, and
# works again for visitors once it is turned back on, since a re-share keeps the domain. The shell reads it.
SHARE_DOMAIN_FILE = Path("data/.state/share_domain")
# Where the runner reports the stack's provisioning state (up / retrying /
# halted, the last error, the next retry time) for the Imbue Studio desktop client;
# removed at unshare along with the rest of the stack.
GATEWAY_STATUS_FILE = STATE_DIR / "status.json"
# The attempts made to bring the stack up since it last stayed up (retry_state.py), which a restarted runner resumes
# its retry schedule from; removed at unshare.
START_ATTEMPTS_FILE = STATE_DIR / "start_attempts.json"

# Local port layout: caddy terminates the share's TLS on HTTPS_PORT (each
# relay's frpc splices its relay bytes into it); the gateway's Flask app
# (forward_auth backend + /_auth/* endpoints) listens on GATEWAY_PORT; each
# frpc's loopback admin server (for `frpc reload`) listens on
# FRPC_ADMIN_PORT_BASE + its slot index.
GATEWAY_PORT = 8791
CADDY_HTTPS_PORT = 8443
FRPC_ADMIN_PORT_BASE = 7401


def frpc_config_path(relay_id: str) -> Path:
    return STATE_DIR / f"frpc-{relay_id}.toml"


def relay_tls_cert_path(relay_id: str) -> Path:
    """Where the certificate this workspace pins for one relay is written for its frpc."""
    return STATE_DIR / f"relay-{relay_id}.crt"


_EXPORT_LINE_PATTERN = re.compile(r"""^export\s+([A-Z0-9_]+)=["']?([^"'\n]*)["']?\s*$""", re.MULTILINE)
# What a web client's origin is: a scheme, a host and at most a port. The value is written into caddy matchers and
# a response header, where a space, a ``*`` or a ``{placeholder}`` would mean something else than an origin.
_WEB_CLIENT_ORIGIN_PATTERN = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?")

# No relay endpoint here: the gateway fetches its relay assignment from the
# connector (relay-token auth) and re-polls, so fleet changes never require
# re-injecting materials.
_REQUIRED_KEYS = (
    "SHARE_WORKSPACE_DOMAIN",
    "SHARE_RELAY_TOKEN",
    "SHARE_CONNECTOR_URL",
    "SHARE_BROKER_URL",
)


class ShareMaterials:
    """The parsed contents of ``share.env``."""

    def __init__(
        self,
        workspace_domain: str,
        relay_token: str,
        connector_url: str,
        broker_url: str,
        chrome_origin: str,
        is_chrome_origin_refused: bool,
    ) -> None:
        self.workspace_domain = workspace_domain
        self.relay_token = relay_token
        self.connector_url = connector_url
        self.broker_url = broker_url
        # The hosted Imbue Studio chrome origin (e.g. https://minds.imbue.com) allowed
        # to embed this workspace in an iframe and probe /_health cross-origin.
        # Empty when the share was created by an older client that did not set
        # SHARE_CHROME_ORIGIN -- embedding + CORS then stay disabled.
        self.chrome_origin = chrome_origin
        # Whether share.env named a SHARE_CHROME_ORIGIN that is no plain http(s) origin, which reads as none.
        self.is_chrome_origin_refused = is_chrome_origin_refused

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ShareMaterials):
            return NotImplemented
        return vars(self) == vars(other)


def share_materials_digest(materials: ShareMaterials) -> str:
    """A digest naming these materials without holding the relay token, for a record kept outside the secrets."""
    return hashlib.sha256(json.dumps(vars(materials), sort_keys=True).encode()).hexdigest()


def parse_share_materials(text: str) -> ShareMaterials | None:
    """Parse share.env text into materials; None when any required key is missing or malformed.

    A ``SHARE_CHROME_ORIGIN`` that is not a plain http(s) origin (a scheme, a host, at most a port) reads as none:
    the share runs with no web client, and the materials say that one was refused. An origin is kept in lower
    case, which is how a browser sends the one every request is compared with.
    """
    values = {match.group(1): match.group(2) for match in _EXPORT_LINE_PATTERN.finditer(text)}
    if any(not values.get(key) for key in _REQUIRED_KEYS):
        return None
    # Optional: absent for shares created before the hosted-chrome rollout.
    named_chrome_origin = values.get("SHARE_CHROME_ORIGIN", "").rstrip("/").lower()
    is_chrome_origin_usable = _WEB_CLIENT_ORIGIN_PATTERN.fullmatch(named_chrome_origin) is not None
    return ShareMaterials(
        workspace_domain=values["SHARE_WORKSPACE_DOMAIN"].lower(),
        relay_token=values["SHARE_RELAY_TOKEN"],
        connector_url=values["SHARE_CONNECTOR_URL"].rstrip("/"),
        broker_url=values["SHARE_BROKER_URL"].rstrip("/"),
        chrome_origin=named_chrome_origin if is_chrome_origin_usable else "",
        is_chrome_origin_refused=bool(named_chrome_origin) and not is_chrome_origin_usable,
    )


def read_share_materials(path: Path) -> ShareMaterials | None:
    """Read + parse the materials file; None when absent or unusable."""
    if not path.exists():
        return None
    try:
        text = path.read_text()
    except OSError:
        return None
    return parse_share_materials(text)


def _relay_token_digest(relay_token: str) -> str:
    return hashlib.sha256(relay_token.encode()).hexdigest()


def _read_signing_secret_bound_to(path: Path, relay_token_digest: str) -> str | None:
    """The stored secret when the file is readable and was minted under this digest; None otherwise."""
    try:
        stored = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(stored, dict):
        return None
    secret = stored.get("secret")
    if not isinstance(secret, str) or not secret:
        return None
    if stored.get("relay_token_sha256") != relay_token_digest:
        return None
    return secret


def load_or_create_signing_secret(path: Path, relay_token: str) -> str:
    """The session-cookie signing secret for the share ``relay_token`` belongs to, persisted with 0600.

    The file records the SHA-256 of the relay token the secret was minted under. A stored secret is
    reused only under that same token; every share mints a new relay token, so a secret left behind by
    an earlier share (an unshare and re-share the runner was down for) is replaced rather than reused,
    and the earlier share's cookies stop verifying. An unreadable or unbound file is replaced the same way.
    """
    relay_token_digest = _relay_token_digest(relay_token)
    existing = _read_signing_secret_bound_to(path, relay_token_digest)
    if existing is not None:
        return existing
    secret = secrets.token_urlsafe(48)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"secret": secret, "relay_token_sha256": relay_token_digest}))
    path.chmod(0o600)
    return secret


def discard_signing_secret(path: Path) -> bool:
    """Delete the signing secret so every session it signed (the owner's included) stops verifying; False when there
    was none to delete."""
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


_VALID_AUTH_LABEL = re.compile(r"^auth-[a-z0-9]{" + str(_AUTH_LABEL_RANDOM_LENGTH) + r"}$")


def _stored_auth_label(path: Path) -> str | None:
    """The file's text, or None when there is no file (a malformed value is returned as is)."""
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return None


def load_or_create_auth_label(path: Path) -> str:
    """The workspace's dedicated ``auth-<rand>`` origin label, generated once and persisted.

    Stable across unshare/re-share (like the cert) so the auth origin does not
    move. A stored value that does not match the expected shape is replaced.

    Two processes can create it at once: the gateway starting the stack on a
    first publish, and the ``agent-access`` CLI minting an invite right after
    that publish. The create is therefore an atomic link of a complete file,
    and the loser answers the winner's label rather than a second one that
    the running gateway would not serve.
    """
    stored = _stored_auth_label(path)
    if stored is not None and _VALID_AUTH_LABEL.match(stored):
        return stored
    suffix = "".join(secrets.choice(_AUTH_LABEL_ALPHABET) for _ in range(_AUTH_LABEL_RANDOM_LENGTH))
    label = f"auth-{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
    temporary.write_text(label)
    temporary.chmod(0o600)
    try:
        if stored is None:
            try:
                os.link(temporary, path)
                return label
            except FileExistsError:
                winner = _stored_auth_label(path)
                if winner is not None and _VALID_AUTH_LABEL.match(winner):
                    return winner
        os.replace(temporary, path)
        return label
    finally:
        temporary.unlink(missing_ok=True)


def record_share_domain(path: Path, workspace_domain: str) -> None:
    """Record the domain the workspace is shared under, rewriting the file only when it names another one (an
    undecodable file names none)."""
    text = f"{workspace_domain}\n"
    try:
        if path.read_text() == text:
            return
    except (FileNotFoundError, UnicodeDecodeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(text)
    temporary.replace(path)
