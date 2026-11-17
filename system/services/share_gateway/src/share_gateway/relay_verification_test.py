import socket

from share_gateway.assignment import RelayAssignment
from share_gateway.relay_verification import is_pinned_certificate_presented
from share_gateway.relay_verification import relay_ids_failing_verification
from share_gateway.testing import self_signed_ip_certificate
from share_gateway.testing import serve_tls


def _unused_loopback_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_a_relay_presenting_its_pinned_certificate_verifies_and_an_impostor_for_the_same_address_does_not() -> None:
    relay_cert, relay_key = self_signed_ip_certificate("127.0.0.1")
    impostor_cert, impostor_key = self_signed_ip_certificate("127.0.0.1")

    with serve_tls(relay_cert, relay_key) as relay_port:
        assert is_pinned_certificate_presented("127.0.0.1", relay_port, relay_cert) is True
    with serve_tls(impostor_cert, impostor_key) as impostor_port:
        assert is_pinned_certificate_presented("127.0.0.1", impostor_port, relay_cert) is False


def test_an_unreachable_relay_is_not_reported_as_presenting_the_wrong_certificate() -> None:
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")

    assert is_pinned_certificate_presented("127.0.0.1", _unused_loopback_port(), relay_cert) is None


def test_a_pinned_certificate_that_does_not_load_is_not_a_verdict() -> None:
    relay_cert, relay_key = self_signed_ip_certificate("127.0.0.1")
    unloadable = "-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----\n"

    with serve_tls(relay_cert, relay_key) as relay_port:
        assert is_pinned_certificate_presented("127.0.0.1", relay_port, unloadable) is None


def test_only_the_relays_answering_with_another_certificate_fail_verification() -> None:
    good_cert, good_key = self_signed_ip_certificate("127.0.0.1")
    pinned_for_impostor, _ = self_signed_ip_certificate("127.0.0.1")
    impostor_cert, impostor_key = self_signed_ip_certificate("127.0.0.1")
    down_cert, _ = self_signed_ip_certificate("127.0.0.1")

    with serve_tls(good_cert, good_key) as good_port, serve_tls(impostor_cert, impostor_key) as impostor_port:
        assignment = RelayAssignment(
            endpoint_by_relay_id={
                "relay-good": ("127.0.0.1", good_port),
                "relay-impostor": ("127.0.0.1", impostor_port),
                "relay-down": ("127.0.0.1", _unused_loopback_port()),
            },
            tls_cert_pem_by_relay_id={
                "relay-good": good_cert,
                "relay-impostor": pinned_for_impostor,
                "relay-down": down_cert,
            },
            poll_seconds=60,
            media_port=None,
            published_endpoints=[],
        )

        assert relay_ids_failing_verification(assignment) == ("relay-impostor",)
