import os
from pathlib import Path

import pytest
from pydantic import SecretStr

from auth_sandbox.environment import (
    DEFAULT_GEO,
    MAX_CALLBACK_PAYLOAD_LENGTH,
    RegionGeo,
    callback_payload_from_environ,
    geo_for_region,
    launcher_seed,
    own_browser_sign_in_environment,
    sandbox_identity,
    sign_in_environment,
)
from auth_sandbox.errors import ServiceConfigurationError
from auth_sandbox.primitives import (
    AUTHORIZATION_URL_FILE_ENV_VAR,
    CALLBACK_PAYLOAD_ENV_VAR,
    REGION_ENV_VAR,
)
from auth_sandbox.session import SessionSettings


@pytest.mark.parametrize(
    ("region", "expected"),
    [
        ("us-east-1", RegionGeo(timezone="America/New_York", country="US")),
        ("us1", RegionGeo(timezone="America/Los_Angeles", country="US")),
        ("us2", RegionGeo(timezone="America/New_York", country="US")),
        ("us-west", RegionGeo(timezone="America/Los_Angeles", country="US")),
        ("US1", RegionGeo(timezone="America/Los_Angeles", country="US")),
        ("us3", RegionGeo(timezone="America/New_York", country="US")),
        ("eu-west-1", RegionGeo(timezone="Europe/Dublin", country="IE")),
        ("eu1", RegionGeo(timezone="Europe/Amsterdam", country="NL")),
        ("ap-northeast-1", RegionGeo(timezone="Asia/Tokyo", country="JP")),
        ("mars", DEFAULT_GEO),
        (None, DEFAULT_GEO),
    ],
)
def test_geo_for_region_takes_the_longest_matching_prefix(
    region: str | None, expected: RegionGeo
) -> None:
    assert geo_for_region(region) == expected


def test_launcher_seed_is_a_stable_decimal_per_workspace() -> None:
    seed = launcher_seed("host-0123456789abcdef0123456789abcdef")
    assert seed == launcher_seed("host-0123456789abcdef0123456789abcdef")
    assert seed.isdigit()
    assert seed != launcher_seed("host-fedcba9876543210fedcba9876543210")
    assert launcher_seed(None).isdigit()


def test_sandbox_identity_takes_the_sessions_timezone_and_seed_and_the_regions_country() -> (
    None
):
    environ = {REGION_ENV_VAR: "us-west-2", "PATH": "/usr/bin"}
    identity = sandbox_identity(
        environ,
        SessionSettings(fingerprint_seed="host-abc", timezone="Europe/Paris"),
    )
    assert identity.region == "us-west-2"
    assert identity.fingerprint_seed == "host-abc"
    assert identity.geo == RegionGeo(timezone="Europe/Paris", country="US")

    without_timezone = sandbox_identity(
        environ, SessionSettings(fingerprint_seed=None, timezone=None)
    )
    assert without_timezone.fingerprint_seed is None
    assert without_timezone.geo == RegionGeo(
        timezone="America/Los_Angeles", country="US"
    )

    bare = sandbox_identity(
        {REGION_ENV_VAR: ""}, SessionSettings(fingerprint_seed=None, timezone=None)
    )
    assert bare.region is None
    assert bare.geo == DEFAULT_GEO


def test_sign_in_environment_pins_the_launcher_and_the_sandbox_store_and_drops_the_gateway() -> (
    None
):
    base = {
        "PATH": "/usr/bin",
        "LATCHKEY_GATEWAY": "http://host.docker.internal:1989",
        "LATCHKEY_GATEWAY_PASSWORD": "inherited",
    }
    identity = sandbox_identity(
        {REGION_ENV_VAR: "eu-west-1"},
        SessionSettings(fingerprint_seed="host-abc", timezone=None),
    )

    environment = sign_in_environment(
        base, identity, Path("/run/auth-sandbox/latchkey"), SecretStr("k3y")
    )

    assert "LATCHKEY_GATEWAY" not in environment
    assert environment["PATH"] == "/usr/bin"
    assert environment["LATCHKEY_GATEWAY_PASSWORD"] == "inherited"
    assert environment["DISPLAY"] == ":99"
    assert environment["XDG_RUNTIME_DIR"] == "/tmp/screen-runtime"
    assert environment["PULSE_SERVER"] == "unix:/tmp/screen-runtime/pulse.sock"
    assert environment["LATCHKEY_DIRECTORY"] == "/run/auth-sandbox/latchkey"
    assert environment["LATCHKEY_ENCRYPTION_KEY"] == "k3y"
    assert environment["LATCHKEY_DISABLE_COUNTING"] == "1"
    assert environment["TILION_NO_ACTIVATE"] == "1"
    assert environment["TILION_TZ"] == "Europe/Dublin"
    assert environment["TILION_COUNTRY"] == "IE"
    assert environment["TILION_SEED"] == launcher_seed("host-abc")
    assert base == {
        "PATH": "/usr/bin",
        "LATCHKEY_GATEWAY": "http://host.docker.internal:1989",
        "LATCHKEY_GATEWAY_PASSWORD": "inherited",
    }


@pytest.mark.parametrize(
    "payload",
    [
        "aHR0cHM6Ly9zdHVkaW8uZXhhbXBsZS5jb20vd2ViL3NpZ24taW4tY2FsbGJhY2s",
        "aHR0cHM6Ly9l_-A~1790000000~c2lnbmF0dXJl",
        "a" * MAX_CALLBACK_PAYLOAD_LENGTH,
    ],
)
def test_a_callback_payload_is_taken_as_the_connector_passed_it(payload: str) -> None:
    assert callback_payload_from_environ({CALLBACK_PAYLOAD_ENV_VAR: payload}) == payload


@pytest.mark.parametrize("environ", [{}, {CALLBACK_PAYLOAD_ENV_VAR: ""}])
def test_a_sandbox_created_with_no_callback_payload_has_none(
    environ: dict[str, str],
) -> None:
    assert callback_payload_from_environ(environ) is None


@pytest.mark.parametrize(
    "payload",
    [
        # A dot separates the parts of the state the payload travels in.
        "aHR0cHM6Ly9l.c2ln",
        "aHR0cHM6Ly9l c2ln",
        "aHR0cHM6Ly9l+c2ln",
        "aHR0cHM6Ly9l/c2ln",
        "aHR0cHM6Ly9l==",
        'aHR0"cHM6Ly9l',
        "aHR0cHM6Ly9l\n",
        "a" * (MAX_CALLBACK_PAYLOAD_LENGTH + 1),
    ],
)
def test_a_callback_payload_outside_its_alphabet_or_its_length_is_refused(
    payload: str,
) -> None:
    with pytest.raises(ServiceConfigurationError, match=CALLBACK_PAYLOAD_ENV_VAR):
        callback_payload_from_environ({CALLBACK_PAYLOAD_ENV_VAR: payload})


def test_a_sign_in_in_the_owners_own_browser_finds_the_stand_in_first_and_is_told_where_the_address_goes() -> (
    None
):
    base = {"PATH": "/usr/local/bin:/usr/bin", "DISPLAY": ":99"}

    environment = own_browser_sign_in_environment(
        base,
        Path("/opt/auth-sandbox/shims"),
        Path("/run/auth-sandbox/authorization_url"),
    )

    assert environment == {
        "PATH": "/opt/auth-sandbox/shims:/usr/local/bin:/usr/bin",
        # Latchkey refuses a browser sign-in where it finds no graphical environment.
        "DISPLAY": ":99",
        AUTHORIZATION_URL_FILE_ENV_VAR: "/run/auth-sandbox/authorization_url",
    }
    assert AUTHORIZATION_URL_FILE_ENV_VAR not in base
    # With no PATH of its own, the rest of the search path is the system's default, not the stand-in alone.
    assert own_browser_sign_in_environment({}, Path("/shims"), Path("/run/url"))[
        "PATH"
    ] == os.pathsep.join(["/shims", os.defpath])
