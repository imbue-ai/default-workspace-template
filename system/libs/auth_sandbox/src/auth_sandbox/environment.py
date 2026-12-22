"""Who the sign-in's browser says it is, and the environment a sign-in runs under.

The sign-in's Fortress launcher needs a timezone and a country pinned (so no geo lookup sits on the critical path)
and a fingerprint seed, which this module derives: the seed from what the session says stands for the workspace
being signed in and the timezone from the user's own zone, both from the session's settings, and the country (and
the timezone, when the session named none) from the region the connector created the sandbox in
(``AUTH_SANDBOX_REGION``). A pooled sandbox is created before anyone claims it, so nothing about the user can come
in its environment.

A sign-in in the owner's own browser opens no browser here. It runs under the same environment with two things
more: the stand-in for ``xdg-open`` first on ``PATH``, and the file that stand-in writes the address to. What such a
sign-in hands latchkey for the authorization request's ``state`` comes in the sandbox's create environment
(``AUTH_SANDBOX_CALLBACK_PAYLOAD``), and names a web client, never a user.
"""

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.mngr_latchkey.encryption_key import LATCHKEY_ENCRYPTION_KEY_ENV_VAR
from pydantic import Field, SecretStr

from auth_sandbox.errors import ServiceConfigurationError
from auth_sandbox.primitives import (
    AUTHORIZATION_URL_FILE_ENV_VAR,
    CALLBACK_PAYLOAD_ENV_VAR,
    DISPLAY_ENV_VAR,
    LATCHKEY_DIRECTORY_ENV_VAR,
    LATCHKEY_DISABLE_COUNTING_ENV_VAR,
    LATCHKEY_GATEWAY_ENV_VAR,
    PATH_ENV_VAR,
    PULSE_SERVER_ENV_VAR,
    REGION_ENV_VAR,
    SCREEN_DISPLAY,
    SCREEN_PULSE_SERVER,
    SCREEN_RUNTIME_DIR,
    TILION_COUNTRY_ENV_VAR,
    TILION_NO_ACTIVATE_ENV_VAR,
    TILION_SEED_ENV_VAR,
    TILION_TZ_ENV_VAR,
    XDG_RUNTIME_DIR_ENV_VAR,
)
from auth_sandbox.session import SessionSettings


class RegionGeo(FrozenModel):
    """The timezone and country the launcher is pinned to for a region."""

    timezone: str = Field(description="An IANA zone name")
    country: str = Field(description="An ISO 3166-1 alpha-2 code")


# A region name (a Modal region, or the connector's own region label) is matched by its first letters, longest
# prefix first; a region none of these match gets UTC and the US, the launcher's own defaults when told nothing.
_GEO_BY_REGION_PREFIX: Final[tuple[tuple[str, RegionGeo], ...]] = (
    # The connector's relay regions: us1 is OVH Hillsboro, us2 OVH Vint Hill.
    ("us1", RegionGeo(timezone="America/Los_Angeles", country="US")),
    ("us2", RegionGeo(timezone="America/New_York", country="US")),
    ("us-west", RegionGeo(timezone="America/Los_Angeles", country="US")),
    ("us-east", RegionGeo(timezone="America/New_York", country="US")),
    ("us", RegionGeo(timezone="America/New_York", country="US")),
    ("ca", RegionGeo(timezone="America/Toronto", country="CA")),
    ("eu-west", RegionGeo(timezone="Europe/Dublin", country="IE")),
    ("eu-central", RegionGeo(timezone="Europe/Berlin", country="DE")),
    ("eu", RegionGeo(timezone="Europe/Amsterdam", country="NL")),
    ("uk", RegionGeo(timezone="Europe/London", country="GB")),
    ("ap-northeast", RegionGeo(timezone="Asia/Tokyo", country="JP")),
    ("ap-southeast", RegionGeo(timezone="Asia/Singapore", country="SG")),
    ("ap-south", RegionGeo(timezone="Asia/Kolkata", country="IN")),
    ("ap", RegionGeo(timezone="Asia/Singapore", country="SG")),
    ("au", RegionGeo(timezone="Australia/Sydney", country="AU")),
    ("sa", RegionGeo(timezone="America/Sao_Paulo", country="BR")),
    ("jp", RegionGeo(timezone="Asia/Tokyo", country="JP")),
    ("in", RegionGeo(timezone="Asia/Kolkata", country="IN")),
)
DEFAULT_GEO: Final[RegionGeo] = RegionGeo(timezone="UTC", country="US")

# The payload is taken as it is and never read here. Its alphabet holds no dot, which separates the parts of the
# ``state`` it travels in, and nothing that would need quoting on a command line.
MAX_CALLBACK_PAYLOAD_LENGTH: Final[int] = 1024
_CALLBACK_PAYLOAD_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_~-]+")

# How many bytes of the session's seed's digest make the launcher's seed: a decimal integer that fits
# whatever width the launcher parses a seed as, stable for the workspace's life.
_SEED_DIGEST_BYTES: Final[int] = 4


class SandboxIdentity(FrozenModel):
    """What the sign-in pins the browser's fingerprint from."""

    region: str | None = Field(
        description="The region the connector created the sandbox in, if it said"
    )
    fingerprint_seed: str | None = Field(
        description="What the session says stands for the workspace being signed in"
    )
    geo: RegionGeo = Field(description="The launcher's timezone and country pins")


@pure
def geo_for_region(region: str | None) -> RegionGeo:
    """The launcher pins a region implies: the longest matching prefix wins; an unknown region gets the default."""
    if region is None:
        return DEFAULT_GEO
    normalized = region.strip().lower()
    for prefix, geo in sorted(_GEO_BY_REGION_PREFIX, key=lambda entry: -len(entry[0])):
        if normalized.startswith(prefix):
            return geo
    return DEFAULT_GEO


@pure
def launcher_seed(fingerprint_seed: str | None) -> str:
    """The launcher's ``TILION_SEED`` for a workspace: one stable decimal per workspace, so a service sees the same
    device across that workspace's sign-ins. A session that named no seed seeds from the empty string."""
    digest = hashlib.sha256((fingerprint_seed or "").encode("utf-8")).digest()
    return str(int.from_bytes(digest[:_SEED_DIGEST_BYTES], "big"))


@pure
def sandbox_identity(
    environ: Mapping[str, str], settings: SessionSettings
) -> SandboxIdentity:
    """The session's timezone when it named one, else the region's; the country is always the region's."""
    region = environ.get(REGION_ENV_VAR) or None
    implied = geo_for_region(region)
    return SandboxIdentity(
        region=region,
        fingerprint_seed=settings.fingerprint_seed,
        geo=RegionGeo(
            timezone=settings.timezone or implied.timezone, country=implied.country
        ),
    )


@pure
def sign_in_environment(
    base: Mapping[str, str],
    identity: SandboxIdentity,
    latchkey_directory: Path,
    latchkey_key: SecretStr,
) -> dict[str, str]:
    """The environment ``latchkey auth browser`` and the Fortress it launches run under.

    On top of ``base``: the Screen's display and audio, the sandbox's latchkey directory and key (the key as the
    operator override ``imbue.mngr_latchkey`` honours, so nothing is minted on disk), counting off, and the
    launcher's pins. ``LATCHKEY_GATEWAY`` is dropped: the sandbox has no gateway, and a local ``latchkey``
    invocation that sees one would try to use it.
    """
    environment = {
        name: value for name, value in base.items() if name != LATCHKEY_GATEWAY_ENV_VAR
    }
    environment.update(
        {
            DISPLAY_ENV_VAR: SCREEN_DISPLAY,
            XDG_RUNTIME_DIR_ENV_VAR: SCREEN_RUNTIME_DIR,
            PULSE_SERVER_ENV_VAR: SCREEN_PULSE_SERVER,
            LATCHKEY_DIRECTORY_ENV_VAR: str(latchkey_directory),
            LATCHKEY_ENCRYPTION_KEY_ENV_VAR: latchkey_key.get_secret_value(),
            LATCHKEY_DISABLE_COUNTING_ENV_VAR: "1",
            TILION_NO_ACTIVATE_ENV_VAR: "1",
            TILION_TZ_ENV_VAR: identity.geo.timezone,
            TILION_COUNTRY_ENV_VAR: identity.geo.country,
            TILION_SEED_ENV_VAR: launcher_seed(identity.fingerprint_seed),
        }
    )
    return environment


@pure
def callback_payload_from_environ(environ: Mapping[str, str]) -> str | None:
    """What the connector created the sandbox with for sign-ins in the owner's own browser, or None for a sandbox
    created with none, which offers no such sign-in.

    Raises:
        ServiceConfigurationError: when it is longer than a payload may be, or holds anything but the base64url
            alphabet and ``~``.
    """
    payload = environ.get(CALLBACK_PAYLOAD_ENV_VAR, "")
    if not payload:
        return None
    if (
        len(payload) > MAX_CALLBACK_PAYLOAD_LENGTH
        or _CALLBACK_PAYLOAD_PATTERN.fullmatch(payload) is None
    ):
        raise ServiceConfigurationError(
            f"{CALLBACK_PAYLOAD_ENV_VAR} must be at most {MAX_CALLBACK_PAYLOAD_LENGTH} characters of the base64url"
            " alphabet and '~'"
        )
    return payload


@pure
def own_browser_sign_in_environment(
    environment: Mapping[str, str], shims_dir: Path, authorization_url_path: Path
) -> dict[str, str]:
    """The environment of a sign-in in the owner's own browser, on top of ``sign_in_environment``'s.

    The directory of the stand-in for ``xdg-open`` goes first on ``PATH``, so the latchkey this program starts opens
    the authorization address with it, and the stand-in is told where to leave the address. The display stays: latchkey
    refuses a browser sign-in where it finds no graphical environment, though this one opens no window.
    """
    return {
        **environment,
        PATH_ENV_VAR: os.pathsep.join(
            [str(shims_dir), environment.get(PATH_ENV_VAR, os.defpath)]
        ),
        AUTHORIZATION_URL_FILE_ENV_VAR: str(authorization_url_path),
    }
