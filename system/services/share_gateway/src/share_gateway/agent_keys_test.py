import base64
from datetime import datetime
from datetime import timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import PublicFormat
from share_grants.agent_grants import fingerprint_of_public_key_line

from share_gateway.agent_access import join_proof_message
from share_gateway.agent_keys import AgentKeyError
from share_gateway.agent_keys import canonical_public_key_line
from share_gateway.agent_keys import is_signed_by_key
from share_gateway.testing import AgentKeyPair
from share_gateway.testing import JOIN_AUDIENCE

# A public key and the fingerprint ``ssh-keygen -lf`` prints for it, so the fingerprint rule here is checked against
# OpenSSH's.
_VECTOR_PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIqI4910CfGV/VLbLTy6XXLKZwm/HZQSG/N0iAG0D29c"
_VECTOR_FINGERPRINT = "SHA256:fe85JkIjo8VPe+XqXJGH5Mau1EMFdK1OdKvJUFicyA8"


def test_canonical_public_key_line_drops_the_comment_and_fingerprints_like_openssh() -> None:
    line, fingerprint = canonical_public_key_line(_VECTOR_PUBLIC_KEY + " agent@laptop")
    assert line == _VECTOR_PUBLIC_KEY
    assert fingerprint == _VECTOR_FINGERPRINT
    assert fingerprint_of_public_key_line(line) == _VECTOR_FINGERPRINT


def test_a_signature_counts_only_for_the_key_that_made_it_and_the_message_it_was_made_over() -> None:
    key, other = AgentKeyPair(), AgentKeyPair()
    proof = key.join_proof(JOIN_AUDIENCE, "7K3M-QX9A-2PFH", datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc))
    signature = base64.b64decode(str(proof["signature"]))
    fingerprint = fingerprint_of_public_key_line(key.public_key_line)
    message = join_proof_message(JOIN_AUDIENCE, "7K3M-QX9A-2PFH", fingerprint, int(str(proof["created_at"])))

    assert is_signed_by_key(key.public_key_line, message, signature)
    assert not is_signed_by_key(other.public_key_line, message, signature)
    assert not is_signed_by_key(key.public_key_line, message + b"x", signature)
    assert not is_signed_by_key(key.public_key_line, message, signature[:-1])


def test_canonical_public_key_line_refuses_other_key_types_and_garbage() -> None:
    rsa_public = generate_private_key(public_exponent=65537, key_size=2048).public_key()
    rsa_line = rsa_public.public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode("ascii")
    with pytest.raises(AgentKeyError):
        canonical_public_key_line(rsa_line)
    with pytest.raises(AgentKeyError):
        canonical_public_key_line("ssh-ed25519 not-base64!!")
    with pytest.raises(AgentKeyError):
        canonical_public_key_line("")
