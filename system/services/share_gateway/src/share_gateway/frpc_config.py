"""frpc.toml rendering: one workspace tunnel to ONE relay of its region.

The runner renders (and runs) one of these per relay in the workspace's
assignment -- the multi-relay design tunnels to every relay of the region, so
any relay can serve any visitor. One ``https``-type proxy claims an EXPLICIT
list of ``<label>.<ws-domain>`` hostnames -- one per registered service plus
the dedicated ``auth`` label -- never the wildcard and never the bare domain.
The relay routes by SNI and drops any hostname it was not told about, so a
scanner that learns the bare domain from Certificate Transparency reaches
nothing. The relay only ever sees ciphertext; the per-share relay token rides
in the client metadata map, and the connector's frps plugin validates it on
Login and checks that every claimed domain is a single label under this
share's domain on NewProxy. frpc trusts only the relay's own certificate (from
the assignment).

A second proxy, ``screen-media`` of type ``tcp``, carries the Screen's WebRTC stream to
visitors the published port cannot reach (the Screen spec, section 15): the relay binds the
share's ``media_port`` and splices each connection to neko's TCP mux at the workspace's
own interface address (``local_address.py`` says why loopback would not do) on the port
below. It is rendered only when the assignment carries a ``media_port`` and the workspace
has an address; the connector accepts exactly that one tcp claim at exactly that port.
"""

from pathlib import Path

# neko's TCP ICE mux inside the workspace (the Screen spec, section 5.1).
SCREEN_MEDIA_LOCAL_PORT = 59000
SCREEN_MEDIA_PROXY_NAME = "screen-media"


def _render_media_proxy(media_port: int | None, local_media_address: str | None, local_media_port: int) -> str:
    if media_port is None or local_media_address is None:
        return ""
    return f"""
[[proxies]]
name = "{SCREEN_MEDIA_PROXY_NAME}"
type = "tcp"
localIP = "{local_media_address}"
localPort = {local_media_port}
remotePort = {media_port}
"""


def render_frpc_toml(
    relay_host: str,
    relay_port: int,
    relay_token: str,
    workspace_domain: str,
    service_labels: list[str],
    auth_label: str,
    local_https_port: int,
    admin_port: int,
    # The relay's certificate, the only one this frpc accepts from it.
    trusted_cert_path: Path,
    media_port: int | None,
    local_media_address: str | None,
    local_media_port: int,
) -> str:
    # Claim exactly the labels the relay should route: every registered
    # service label plus the auth label. Sorted + de-duplicated for a stable,
    # reload-friendly render. The auth label is always claimed (the login
    # callback must be reachable even before any app is granted).
    claimed_labels = sorted({auth_label, *service_labels})
    custom_domains = ", ".join(f'"{label}.{workspace_domain}"' for label in claimed_labels)
    return f"""\
# Rendered by share-gateway -- do not edit; re-rendered on every share change.
serverAddr = "{relay_host}"
serverPort = {relay_port}

# Keep retrying when this relay is down at start: with several relays per
# region, one being unreachable must not kill its tunnel process for good
# (frp's default exits on a failed FIRST login).
loginFailExit = false

# Tight heartbeats bound the window in which a wedged relay still "holds" this
# tunnel (visitors spliced there would hang until eviction).
transport.heartbeatInterval = 10
transport.heartbeatTimeout = 30

# Encrypt the frpc<->frps control channel (the relay token travels over it),
# and accept only this relay's certificate: without a trusted file frpc skips
# verification.
transport.tls.enable = true
transport.tls.trustedCaFile = "{trusted_cert_path}"

# Loopback admin server so `frpc reload` can hot-add a service claimed while
# shared without dropping the control connection (live viewers stay connected).
webServer.addr = "127.0.0.1"
webServer.port = {admin_port}

user = "{workspace_domain.split(".", 1)[0]}"

[metadatas]
relay_token = "{relay_token}"
# Tells the connector this frpc pins its relay, so it can later refuse
# gateways that do not.
relay_tls_pinned = "true"

[[proxies]]
name = "share"
type = "https"
localIP = "127.0.0.1"
localPort = {local_https_port}
customDomains = [{custom_domains}]
# Prefix each spliced connection with a PROXY protocol v2 header carrying the
# real client address the relay saw, so caddy (whose listener wrapper consumes
# it) can tell a scanner from a visitor instead of seeing every connection as
# frpc on 127.0.0.1.
transport.proxyProtocolVersion = "v2"
{_render_media_proxy(media_port, local_media_address, local_media_port)}"""
