import json
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from werkzeug.wrappers import Request
from werkzeug.wrappers import Response

from share_gateway.certs import CertProvisioningError
from share_gateway.certs import build_share_csr
from share_gateway.certs import cert_matches_share
from share_gateway.certs import cert_needs_renewal
from share_gateway.certs import classify_connector_refusal
from share_gateway.certs import load_or_create_workspace_key
from share_gateway.certs import request_certificate
from share_gateway.testing import serve_wsgi

_DOMAIN = "host-" + "a" * 32 + "." + "b" * 32 + ".us1.imbueminds.com"


def _self_signed(sans: list[str], days_valid: int) -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.now(timezone.utc)
    cert = (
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
    return cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")


def test_workspace_key_is_created_once_with_0600(tmp_path: Path) -> None:
    key_path = tmp_path / "key.pem"
    first = load_or_create_workspace_key(key_path)
    second = load_or_create_workspace_key(key_path)
    assert first.private_numbers() == second.private_numbers()
    assert (key_path.stat().st_mode & 0o777) == 0o600


def test_build_share_csr_claims_domain_and_wildcard_only(tmp_path: Path) -> None:
    key = load_or_create_workspace_key(tmp_path / "key.pem")

    csr_pem = build_share_csr(key, _DOMAIN)

    csr = x509.load_pem_x509_csr(csr_pem.encode())
    assert csr.is_signature_valid
    sans = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert set(sans.get_values_for_type(x509.DNSName)) == {_DOMAIN, f"*.{_DOMAIN}"}
    assert list(csr.subject) == []


def test_cert_matches_share_compares_sans() -> None:
    good = _self_signed([_DOMAIN, f"*.{_DOMAIN}"], days_valid=60)
    assert cert_matches_share(good, _DOMAIN) is True
    wrong = _self_signed(["other.example.com"], days_valid=60)
    assert cert_matches_share(wrong, _DOMAIN) is False
    assert cert_matches_share("garbage", _DOMAIN) is False


def test_cert_needs_renewal_by_threshold() -> None:
    fresh = _self_signed([_DOMAIN], days_valid=60)
    assert cert_needs_renewal(fresh) is False
    expiring = _self_signed([_DOMAIN], days_valid=10)
    assert cert_needs_renewal(expiring) is True
    assert cert_needs_renewal("garbage") is True


def test_connector_refusals_are_retryable_only_for_throttling_and_server_errors() -> None:
    assert classify_connector_refusal(429, "900") == (True, 900)
    assert classify_connector_refusal(503, " 120 ") == (True, 120)
    assert classify_connector_refusal(502, None) == (True, None)
    assert classify_connector_refusal(408, None) == (True, None)
    assert classify_connector_refusal(400, None) == (False, None)
    assert classify_connector_refusal(401, "60") == (False, 60)


def test_http_date_retry_after_is_ignored() -> None:
    assert classify_connector_refusal(429, "Sun, 13 Sep 2026 12:00:00 GMT") == (True, None)


def test_a_connector_refusal_carries_its_refusal_code_and_is_permanent(tmp_path: Path) -> None:
    refusal = {"detail": {"code": "csr_key_mismatch", "message": "this share's certificates are bound to key 1f80"}}

    @Request.application
    def connector(request: Request) -> Response:
        return Response(json.dumps(refusal), status=409, mimetype="application/json")

    csr_pem = build_share_csr(load_or_create_workspace_key(tmp_path / "key.pem"), _DOMAIN)
    with serve_wsgi(connector) as connector_url:
        with pytest.raises(CertProvisioningError) as raised:
            request_certificate(connector_url, "tok", csr_pem)

    assert raised.value.refusal_code == "csr_key_mismatch"
    assert raised.value.is_retryable is False
