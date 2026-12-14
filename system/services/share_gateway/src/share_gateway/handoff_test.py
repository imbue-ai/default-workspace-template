import json
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from share_gateway.handoff import HandoffVerificationError
from share_gateway.handoff import JwksCache
from share_gateway.handoff import SingleUseJtiRegistry
from share_gateway.handoff import verify_handoff_token
from share_gateway.identity import RequesterIdentity
from share_gateway.testing import serve_json

_DOMAIN = "host-" + "a" * 32 + "." + "b" * 32 + ".us1.imbueminds.com"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KID = "kid-abc"


def _cache() -> JwksCache:
    return JwksCache("https://accounts.example.com/share/jwks.json", preloaded_keys_by_kid={_KID: _KEY.public_key()})


def _token(
    nonce: str = "n1",
    jti: str = "j1",
    kid: str = _KID,
    ttl_seconds: int = 60,
    email: str = "a@b.co",
    is_owner: bool = False,
    sub: str | None = "u1",
    display_name: str | None = None,
    avatar_url: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "email": email,
        "owner": is_owner,
        "aud": _DOMAIN,
        "jti": jti,
        "nonce": nonce,
        "iat": now,
        "exp": now + timedelta(seconds=ttl_seconds),
    }
    if sub is not None:
        payload["sub"] = sub
    if display_name is not None:
        payload["display_name"] = display_name
    if avatar_url is not None:
        payload["avatar_url"] = avatar_url
    return jwt.encode(payload, _KEY, algorithm="RS256", headers={"kid": kid})


def test_a_warmed_cache_holds_the_brokers_keys_without_a_fetch_at_the_first_login() -> None:
    jwks = {"keys": [{**json.loads(RSAAlgorithm.to_jwk(_KEY.public_key())), "kid": _KID}]}
    with serve_json(jwks) as jwks_url:
        cache = JwksCache(jwks_url)
        cache.warm()

    # The broker is gone by now: a key that is answered was fetched by the warm-up.
    assert cache.key_for_kid(_KID).public_numbers() == _KEY.public_key().public_numbers()


def test_a_warm_up_that_cannot_reach_the_broker_leaves_the_fetch_to_the_first_login() -> None:
    with serve_json({"keys": []}) as jwks_url:
        unreachable_url = jwks_url
    cache = JwksCache(unreachable_url)

    cache.warm()

    with pytest.raises(HandoffVerificationError, match="could not fetch broker JWKS"):
        cache.key_for_kid(_KID)


def test_valid_token_returns_the_identity_record_and_not_owner_by_default() -> None:
    result = verify_handoff_token(_token(), "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())
    assert result == RequesterIdentity(user_id="u1", email="a@b.co", is_owner=False)


def test_profile_claims_from_an_older_broker_are_ignored() -> None:
    token = _token(display_name="Ada", avatar_url="https://accounts.example.com/users/u1/avatar/9a7b")
    result = verify_handoff_token(token, "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())
    assert result == RequesterIdentity(user_id="u1", email="a@b.co", is_owner=False)
    assert "display_name" not in vars(result)
    assert "avatar_url" not in vars(result)


def test_token_without_a_subject_is_rejected() -> None:
    with pytest.raises(HandoffVerificationError):
        verify_handoff_token(_token(sub=None), "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())


def test_valid_token_carries_owner_claim() -> None:
    result = verify_handoff_token(_token(is_owner=True), "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())
    assert result.is_owner is True


def test_expired_token_is_rejected() -> None:
    with pytest.raises(HandoffVerificationError):
        verify_handoff_token(_token(ttl_seconds=-10), "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())


def test_nonce_mismatch_is_rejected() -> None:
    with pytest.raises(HandoffVerificationError):
        verify_handoff_token(_token(nonce="other"), "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())


def test_jti_is_single_use() -> None:
    registry = SingleUseJtiRegistry()
    verify_handoff_token(_token(), "n1", _DOMAIN, _cache(), registry)
    with pytest.raises(HandoffVerificationError):
        verify_handoff_token(_token(), "n1", _DOMAIN, _cache(), registry)


def test_forged_signature_is_rejected() -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    forged = jwt.encode(
        {
            "sub": "u1",
            "email": "a@b.co",
            "aud": _DOMAIN,
            "jti": "j9",
            "nonce": "n1",
            "iat": now,
            "exp": now + timedelta(seconds=60),
        },
        other_key,
        algorithm="RS256",
        headers={"kid": _KID},
    )
    with pytest.raises(HandoffVerificationError):
        verify_handoff_token(forged, "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())


def test_garbage_token_is_rejected() -> None:
    with pytest.raises(HandoffVerificationError):
        verify_handoff_token("garbage", "n1", _DOMAIN, _cache(), SingleUseJtiRegistry())


def test_a_refreshed_jwks_verifies_with_the_brokers_public_key_and_drops_a_private_one() -> None:
    leaked_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwks = {
        "keys": [
            {**RSAAlgorithm.to_jwk(_KEY.public_key(), as_dict=True), "kid": _KID},
            {**RSAAlgorithm.to_jwk(leaked_private_key, as_dict=True), "kid": "kid-private"},
        ]
    }

    with serve_json(jwks) as jwks_url:
        cache = JwksCache(jwks_url)
        result = verify_handoff_token(_token(), "n1", _DOMAIN, cache, SingleUseJtiRegistry())
        with pytest.raises(HandoffVerificationError, match="no key 'kid-private'"):
            cache.key_for_kid("kid-private")

    assert result == RequesterIdentity(user_id="u1", email="a@b.co", is_owner=False)
