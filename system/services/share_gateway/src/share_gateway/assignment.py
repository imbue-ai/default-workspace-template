"""The relay assignment: which relays this workspace's tunnels should dial right now.

Fetched from the connector's ``GET /shares/assignment`` (authenticated by the
share's relay token) and re-polled every ``poll_seconds``, so server-side fleet
changes converge without anyone touching the workspace. The last answer is
cached on disk under ``data/.state/share_gateway/`` so a container restart
brings the tunnels up even while the connector is unreachable.

Each relay comes with the certificate its frps serves, which that relay's frpc
pins. A relay the connector has no certificate for is left out, and an answer
that leaves every relay out is still the answer: the cache stands in only when
no answer arrived, never for a certificate the connector withdrew.

One refusal is an answer too: HTTP 401 says the relay token names no active
share on the connector any more (the share was turned off, retired or
suspended there while this workspace kept its ``share.env``). It is raised as
``RelayTokenUnrecognizedError`` and the cache never stands in for it.
"""

import json
from pathlib import Path

import httpx
from share_grants.json_values import is_json_object

from share_gateway.log import log as _log

_ASSIGNMENT_TIMEOUT_SECONDS = 30.0

# Fallback when the connector's answer omits or corrupts poll_seconds.
DEFAULT_POLL_SECONDS = 60

_PEM_CERTIFICATE_HEADER = "-----BEGIN CERTIFICATE-----"

# What the connector answers a relay token that names no active share.
_RELAY_TOKEN_UNRECOGNIZED_STATUS_CODE = 401


class RelayTokenUnrecognizedError(RuntimeError):
    """Raised when the connector answers that the share's relay token names no active share (HTTP 401).

    Nothing here can tell a share that is gone from an answer given in error, so the caller takes the tunnels
    down and keeps asking, slowly.
    """

    def __init__(self) -> None:
        super().__init__(
            "the connector no longer recognizes this share's relay token (HTTP 401 from /shares/assignment)"
        )


_MEDIA_PROTOCOLS = ("tcp", "udp")


class PublishedEndpoint:
    """One published port of the workspace's host as the connector reports it: where a guest port is reachable."""

    def __init__(self, host: str, port: int, protocol: str, guest_port: int) -> None:
        self.host = host
        self.port = port
        # ``tcp`` or ``udp``, lower-case.
        self.protocol = protocol
        self.guest_port = guest_port

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PublishedEndpoint):
            return NotImplemented
        return vars(self) == vars(other)

    def __repr__(self) -> str:
        return f"PublishedEndpoint({vars(self)!r})"


class RelayAssignment:
    """One assignment answer: the relay endpoints to tunnel to, each relay's pinned certificate, the re-poll
    interval, and the Screen's media port and published endpoints when the connector knows them
    (specs/screen-studio-integration/spec.md section 6.1)."""

    def __init__(
        self,
        endpoint_by_relay_id: dict[str, tuple[str, int]],
        tls_cert_pem_by_relay_id: dict[str, str],
        poll_seconds: int,
        media_port: int | None,
        published_endpoints: list[PublishedEndpoint],
    ) -> None:
        # relay_id -> (host, port) of that relay's tunnel-control endpoint.
        self.endpoint_by_relay_id = endpoint_by_relay_id
        self.tls_cert_pem_by_relay_id = tls_cert_pem_by_relay_id
        self.poll_seconds = poll_seconds
        # The relay port every frpc claims for the Screen's ``screen-media`` tcp proxy; None from a connector
        # or a share without one, in which case no such proxy is rendered.
        self.media_port = media_port
        # The box's own published ports (a cloud workspace); empty for a local one.
        self.published_endpoints = published_endpoints

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RelayAssignment):
            return NotImplemented
        return vars(self) == vars(other)


def _split_endpoint(endpoint: str) -> tuple[str, int] | None:
    host, separator, port_text = endpoint.rpartition(":")
    if not separator or not host or not port_text.isdigit():
        return None
    return (host, int(port_text))


def _parse_port(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 < raw < 65536 else None


def _parse_published_endpoints(raw_endpoints: object) -> list[PublishedEndpoint]:
    """The ``published_endpoints`` entries that are whole; the key is absent from an older connector."""
    if not isinstance(raw_endpoints, list):
        return []
    endpoints: list[PublishedEndpoint] = []
    for entry in raw_endpoints:
        if not is_json_object(entry):
            continue
        host = entry.get("host")
        port = _parse_port(entry.get("port"))
        guest_port = _parse_port(entry.get("guest_port"))
        protocol = str(entry.get("protocol", "")).lower()
        if not isinstance(host, str) or not host or port is None or guest_port is None:
            continue
        if protocol not in _MEDIA_PROTOCOLS:
            continue
        endpoints.append(PublishedEndpoint(host=host, port=port, protocol=protocol, guest_port=guest_port))
    return endpoints


class _RelayEntries:
    """The well-formed entries of an assignment's ``relay_endpoints``, split by whether they carry a certificate."""

    def __init__(self, body: object) -> None:
        self.endpoint_by_relay_id: dict[str, tuple[str, int]] = {}
        self.tls_cert_pem_by_relay_id: dict[str, str] = {}
        unpinned_relay_ids: list[str] = []
        raw_endpoints = body.get("relay_endpoints") if is_json_object(body) else None
        for entry in raw_endpoints if isinstance(raw_endpoints, list) else []:
            if not is_json_object(entry):
                continue
            relay_id = entry.get("relay_id")
            split = _split_endpoint(str(entry.get("endpoint", "")))
            if not isinstance(relay_id, str) or not relay_id or split is None:
                continue
            tls_cert_pem = entry.get("tls_cert_pem")
            if not isinstance(tls_cert_pem, str) or not tls_cert_pem.startswith(_PEM_CERTIFICATE_HEADER):
                unpinned_relay_ids.append(relay_id)
                continue
            self.endpoint_by_relay_id[relay_id] = split
            self.tls_cert_pem_by_relay_id[relay_id] = tls_cert_pem
        self.unpinned_relay_ids = tuple(sorted(unpinned_relay_ids))


def parse_assignment(body: object) -> RelayAssignment | None:
    """Parse an assignment response body; None when it is not one (no ``relay_endpoints`` list).

    An assignment whose relays all lack a usable endpoint or certificate has no relay to tunnel to.
    """
    if not is_json_object(body) or not isinstance(body.get("relay_endpoints"), list):
        return None
    entries = _RelayEntries(body)
    raw_poll = body.get("poll_seconds")
    poll_seconds = raw_poll if isinstance(raw_poll, int) and raw_poll > 0 else DEFAULT_POLL_SECONDS
    return RelayAssignment(
        endpoint_by_relay_id=entries.endpoint_by_relay_id,
        tls_cert_pem_by_relay_id=entries.tls_cert_pem_by_relay_id,
        poll_seconds=poll_seconds,
        media_port=_parse_port(body.get("media_port")),
        published_endpoints=_parse_published_endpoints(body.get("published_endpoints")),
    )


def changed_relay_ids(previous: RelayAssignment, current: RelayAssignment) -> list[str]:
    """Relays in both assignments whose endpoint or certificate changed: their frpc must be restarted.

    A reload cannot re-dial or re-verify, so a running frpc keeps its old
    relay address and pinned certificate until it is restarted.
    """
    return sorted(
        relay_id
        for relay_id in set(previous.endpoint_by_relay_id) & set(current.endpoint_by_relay_id)
        if previous.endpoint_by_relay_id[relay_id] != current.endpoint_by_relay_id[relay_id]
        or previous.tls_cert_pem_by_relay_id[relay_id] != current.tls_cert_pem_by_relay_id[relay_id]
    )


def fetch_assignment(connector_url: str, relay_token: str) -> RelayAssignment | None:
    """One assignment fetch from the connector; None (logged) on any transport/shape failure.

    Raises :class:`RelayTokenUnrecognizedError` when the connector does not recognize the relay token.
    """
    try:
        response = httpx.get(
            f"{connector_url}/shares/assignment",
            headers={"Authorization": f"Bearer {relay_token}"},
            timeout=_ASSIGNMENT_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        _log(f"assignment fetch failed: {exc}")
        return None
    if response.status_code == _RELAY_TOKEN_UNRECOGNIZED_STATUS_CODE:
        _log(f"assignment fetch refused the relay token ({response.status_code}): {response.text[:200]}")
        raise RelayTokenUnrecognizedError()
    if response.status_code != 200:
        _log(f"assignment fetch rejected ({response.status_code}): {response.text[:200]}")
        return None
    try:
        body = response.json()
    except ValueError:
        _log("assignment fetch returned non-JSON")
        return None
    assignment = parse_assignment(body)
    unpinned_relay_ids = _RelayEntries(body).unpinned_relay_ids
    if unpinned_relay_ids:
        _log(f"not tunneling to relays with no certificate to pin yet: {', '.join(unpinned_relay_ids)}")
    if assignment is None:
        _log(f"assignment fetch returned no relay assignment: {str(body)[:200]}")
    return assignment


def read_cached_assignment(cache_path: Path) -> RelayAssignment | None:
    if not cache_path.exists():
        return None
    try:
        raw = json.loads(cache_path.read_text())
    except (OSError, ValueError) as exc:
        _log(f"assignment cache unreadable: {exc}")
        return None
    return parse_assignment(raw)


def write_cached_assignment(cache_path: Path, assignment: RelayAssignment) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "relay_endpoints": [
            {
                "relay_id": relay_id,
                "endpoint": f"{host}:{port}",
                "tls_cert_pem": assignment.tls_cert_pem_by_relay_id[relay_id],
            }
            for relay_id, (host, port) in sorted(assignment.endpoint_by_relay_id.items())
        ],
        "poll_seconds": assignment.poll_seconds,
        "media_port": assignment.media_port,
        "published_endpoints": [vars(endpoint) for endpoint in assignment.published_endpoints],
    }
    cache_path.write_text(json.dumps(payload))


def load_assignment(connector_url: str, relay_token: str, cache_path: Path) -> RelayAssignment | None:
    """Fetch the current assignment (caching it); fall back to the cache only when no answer was fetched.

    Raises :class:`RelayTokenUnrecognizedError`, with the cache left unread, when the connector does not recognize
    the relay token.
    """
    fetched = fetch_assignment(connector_url, relay_token)
    if fetched is not None:
        # The cache only serves a later start that finds the connector down, so a disk that refuses it costs
        # this answer nothing.
        try:
            write_cached_assignment(cache_path, fetched)
        except OSError as exc:
            _log(f"could not cache the relay assignment at {cache_path}: {exc}")
        return fetched
    cached = read_cached_assignment(cache_path)
    if cached is not None:
        _log("using the cached relay assignment")
    return cached
