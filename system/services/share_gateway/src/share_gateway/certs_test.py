import json
from pathlib import Path

import pytest
from cryptography import x509
from werkzeug.wrappers import Request
from werkzeug.wrappers import Response

from share_gateway.certs import CertProvisioningError
from share_gateway.certs import build_share_csr
from share_gateway.certs import cert_matches_share
from share_gateway.certs import cert_needs_renewal
from share_gateway.certs import classify_connector_refusal
from share_gateway.certs import create_workspace_key_unless_present
from share_gateway.certs import ensure_share_certificate
from share_gateway.certs import load_or_create_workspace_key
from share_gateway.certs import request_certificate
from share_gateway.testing import CERTIFICATE_PATH
from share_gateway.testing import FakeConnector
from share_gateway.testing import self_signed_dns_certificate
from share_gateway.testing import serve_connector
from share_gateway.testing import serve_wsgi

_DOMAIN = "host-" + "a" * 32 + "." + "b" * 32 + ".us1.imbueminds.com"


def test_workspace_key_is_created_once_with_0600(tmp_path: Path) -> None:
    key_path = tmp_path / "key.pem"
    first = load_or_create_workspace_key(key_path)
    second = load_or_create_workspace_key(key_path)
    assert first.private_numbers() == second.private_numbers()
    assert (key_path.stat().st_mode & 0o777) == 0o600
    # The key was written beside its place, and nothing is left there.
    assert [each.name for each in tmp_path.iterdir()] == ["key.pem"]


def test_a_workspace_key_that_came_to_be_in_place_is_kept_and_is_the_key_answered(tmp_path: Path) -> None:
    key_path = tmp_path / "key.pem"
    # A web create's connector put its key in place after this gateway found none.
    first_in_place = load_or_create_workspace_key(key_path)
    key_text = key_path.read_bytes()

    create_workspace_key_unless_present(key_path)

    assert key_path.read_bytes() == key_text
    assert load_or_create_workspace_key(key_path).private_numbers() == first_in_place.private_numbers()
    assert [each.name for each in tmp_path.iterdir()] == ["key.pem"]


def test_build_share_csr_claims_domain_and_wildcard_only(tmp_path: Path) -> None:
    key = load_or_create_workspace_key(tmp_path / "key.pem")

    csr_pem = build_share_csr(key, _DOMAIN)

    csr = x509.load_pem_x509_csr(csr_pem.encode())
    assert csr.is_signature_valid
    sans = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert set(sans.get_values_for_type(x509.DNSName)) == {_DOMAIN, f"*.{_DOMAIN}"}
    assert list(csr.subject) == []


def test_cert_matches_share_compares_sans() -> None:
    good = self_signed_dns_certificate([_DOMAIN, f"*.{_DOMAIN}"], days_valid=60)
    assert cert_matches_share(good, _DOMAIN) is True
    wrong = self_signed_dns_certificate(["other.example.com"], days_valid=60)
    assert cert_matches_share(wrong, _DOMAIN) is False
    assert cert_matches_share("garbage", _DOMAIN) is False


def test_cert_needs_renewal_by_threshold() -> None:
    fresh = self_signed_dns_certificate([_DOMAIN], days_valid=60)
    assert cert_needs_renewal(fresh) is False
    expiring = self_signed_dns_certificate([_DOMAIN], days_valid=10)
    assert cert_needs_renewal(expiring) is True
    assert cert_needs_renewal("garbage") is True


def test_connector_refusals_are_retryable_only_for_throttling_server_errors_and_an_unrecognized_relay_token() -> None:
    assert classify_connector_refusal(429, "900") == (True, 900)
    assert classify_connector_refusal(503, " 120 ") == (True, 120)
    assert classify_connector_refusal(502, None) == (True, None)
    assert classify_connector_refusal(408, None) == (True, None)
    # A relay token the connector does not recognize: an answer given in error must not end the share for good.
    assert classify_connector_refusal(401, None) == (True, None)
    assert classify_connector_refusal(400, None) == (False, None)
    assert classify_connector_refusal(403, "60") == (False, 60)


def test_http_date_retry_after_is_ignored() -> None:
    assert classify_connector_refusal(429, "Sun, 13 Sep 2026 12:00:00 GMT") == (True, None)


def test_a_csr_key_mismatch_refusal_needs_support_and_is_permanent(tmp_path: Path) -> None:
    refusal = {"detail": {"code": "csr_key_mismatch", "message": "this share's certificates are bound to key 1f80"}}

    @Request.application
    def connector(request: Request) -> Response:
        return Response(json.dumps(refusal), status=409, mimetype="application/json")

    csr_pem = build_share_csr(load_or_create_workspace_key(tmp_path / "key.pem"), _DOMAIN)
    with serve_wsgi(connector) as connector_url:
        with pytest.raises(CertProvisioningError) as raised:
            request_certificate(connector_url, "tok", csr_pem)

    assert raised.value.is_support_needed is True
    assert raised.value.is_retryable is False


def test_a_certificate_is_not_asked_for_when_its_directory_cannot_keep_it(tmp_path: Path) -> None:
    connector = FakeConnector({CERTIFICATE_PATH: [(200, {"cert_chain_pem": "never stored"})]})
    key_path = tmp_path / "share_tls" / "key.pem"
    load_or_create_workspace_key(key_path)
    # A directory where the probe file belongs refuses the write, for any user.
    (tmp_path / "share_tls" / ".write-probe").mkdir()

    with serve_connector(connector) as connector_url:
        with pytest.raises(OSError):
            ensure_share_certificate(
                key_path=key_path,
                cert_path=tmp_path / "share_tls" / "cert.pem",
                workspace_domain=_DOMAIN,
                connector_url=connector_url,
                relay_token="tok",
            )

    assert connector.requests == []


def test_a_certificate_the_directory_can_keep_is_asked_for_and_stored_and_the_probe_is_removed(
    tmp_path: Path,
) -> None:
    chain_pem = self_signed_dns_certificate([_DOMAIN, f"*.{_DOMAIN}"], days_valid=90)
    connector = FakeConnector({CERTIFICATE_PATH: [(200, {"cert_chain_pem": chain_pem})]})
    cert_path = tmp_path / "share_tls" / "cert.pem"

    with serve_connector(connector) as connector_url:
        ensure_share_certificate(
            key_path=tmp_path / "share_tls" / "key.pem",
            cert_path=cert_path,
            workspace_domain=_DOMAIN,
            connector_url=connector_url,
            relay_token="tok",
        )

    assert cert_path.read_text() == chain_pem
    assert sorted(path.name for path in cert_path.parent.iterdir()) == ["cert.pem", "key.pem"]
    assert connector.requests == [(CERTIFICATE_PATH, "Bearer tok")]
