"""Check that each relay presents the control-port certificate pinned for it.

An frpc that pins its relay's certificate refuses a server presenting any
other one, but it logs that refusal only as ``session shutdown``, so the
gateway would keep reporting the share as up while that tunnel stays down. The
gateway therefore makes the same check itself: a TLS handshake to each relay's
control port that trusts only the pinned certificate, as frpc does, with the
relay's address as the name to verify.
"""

import socket
import ssl

from share_gateway.assignment import RelayAssignment
from share_gateway.log import log as _log

_HANDSHAKE_TIMEOUT_SECONDS = 5.0


def is_pinned_certificate_presented(host: str, port: int, pinned_cert_pem: str) -> bool | None:
    """Whether the server at ``host:port`` presents ``pinned_cert_pem``; None when it could not be checked (logged)."""
    try:
        context = ssl.create_default_context(cadata=pinned_cert_pem)
        with socket.create_connection((host, port), timeout=_HANDSHAKE_TIMEOUT_SECONDS) as raw_socket:
            with context.wrap_socket(raw_socket, server_hostname=host):
                return True
    except ssl.SSLCertVerificationError:
        return False
    except OSError as exc:
        _log(f"Could not check the certificate of the relay at {host}:{port}: {exc}")
        return None


def relay_ids_failing_verification(assignment: RelayAssignment) -> tuple[str, ...]:
    """The assigned relays that answered with a certificate other than the one pinned for them."""
    return tuple(
        relay_id
        for relay_id, (host, port) in sorted(assignment.endpoint_by_relay_id.items())
        if is_pinned_certificate_presented(host, port, assignment.tls_cert_pem_by_relay_id[relay_id]) is False
    )
