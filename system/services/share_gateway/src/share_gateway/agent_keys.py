"""The checks of a visiting agent's key that need a key library: that it is exactly an Ed25519 OpenSSH key, and that
a signature was made with its private half."""

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_ssh_public_key
from share_grants.agent_grants import fingerprint_of_public_key_line


class AgentKeyError(ValueError):
    """Raised when a public key is not a usable Ed25519 OpenSSH key."""


def canonical_public_key_line(raw_line: str) -> tuple[str, str]:
    """``(key line, fingerprint)`` for an Ed25519 OpenSSH public key line; any comment is dropped.

    Raises AgentKeyError for anything that is not exactly an Ed25519 key.
    """
    parts = raw_line.strip().split()
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise AgentKeyError("public key must be an ssh-ed25519 OpenSSH public key line")
    line = f"{parts[0]} {parts[1]}"
    try:
        key = load_ssh_public_key(line.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise AgentKeyError(f"public key could not be parsed: {exc}") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise AgentKeyError("public key must be an Ed25519 key")
    return line, fingerprint_of_public_key_line(line)


def is_signed_by_key(public_key_line: str, message: bytes, signature: bytes) -> bool:
    """Whether ``signature`` is the Ed25519 signature of ``message`` under a key ``canonical_public_key_line`` answered."""
    key = load_ssh_public_key(public_key_line.encode("ascii"))
    if not isinstance(key, Ed25519PublicKey):
        return False
    try:
        key.verify(signature, message)
    except InvalidSignature:
        return False
    return True
