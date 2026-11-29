"""The claim: what turns a blank sandbox (one of the warm pool's, or one made on demand) into one user's for one
sign-in.

The connector writes ``/run/auth-sandbox-claim.json`` when it hands the sandbox to a user:

    {"control_token_sha256": "<lower-case hex>", "screen_token_sha256": "<lower-case hex>",
     "expires_at": <unix seconds>}

``auth-sandbox-await-claim``, which the boot script starts before supervisord, polls for it, installs the first one
that validates as the two digest files the sandbox's service and the Screen's gate read, and returns at
``expires_at``; the boot script answers that by stopping supervisord and exiting, which ends the sandbox. A claim
that does not validate is logged and ignored, so the sandbox stays unusable and the connector destroys it; the
watcher reads the file again only once it changes.
"""

import json
import math
import os
import re
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from loguru import logger
from pydantic import Field

from auth_sandbox.errors import ClaimFileError
from auth_sandbox.interfaces import ClockInterface
from auth_sandbox.runtime_files import write_private_file

CLAIM_POLL_INTERVAL_SECONDS: Final[float] = 0.25

_SHA256_HEX_PATTERN: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")


class Claim(FrozenModel):
    """The claim file, validated."""

    control_token_sha256: str = Field(
        description="The lower-case hex SHA-256 of the token that admits a caller to the sandbox's service"
    )
    screen_token_sha256: str = Field(
        description="The lower-case hex SHA-256 of the Screen's owner token"
    )
    expires_at: float = Field(description="When the session ends, in unix seconds")


class ClaimPaths(FrozenModel):
    """Where the claim is read from and installed to."""

    claim_path: Path = Field(description="The file the connector writes")
    control_token_sha256_path: Path = Field(
        description="The digest file the sandbox's service reads per request"
    )
    screen_token_sha256_path: Path = Field(
        description="The digest file the Screen's gate reads per request"
    )


class _FileStamp(FrozenModel):
    """Enough of a file's metadata to tell a rewrite (the connector's rename makes a new inode) from the same file."""

    inode: int = Field(description="st_ino")
    modified_ns: int = Field(description="st_mtime_ns")
    size: int = Field(description="st_size")


@pure
def _digest(document: dict[str, object], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str) or _SHA256_HEX_PATTERN.fullmatch(value) is None:
        raise ClaimFileError(f"the claim's {name} must be 64 lower-case hex digits")
    return value


@pure
def parse_claim(text: str) -> Claim:
    """Parse the claim file; a field it does not know is ignored.

    Raises:
        ClaimFileError: when the text is not that shape.
    """
    try:
        document = json.loads(text)
    except json.JSONDecodeError as e:
        raise ClaimFileError(
            f"the claim is not valid JSON: {e.msg} at line {e.lineno}"
        ) from e
    if not isinstance(document, dict):
        raise ClaimFileError("the claim must hold a JSON object")
    control_token_sha256 = _digest(document, "control_token_sha256")
    screen_token_sha256 = _digest(document, "screen_token_sha256")
    expires_at = document.get("expires_at")
    # bool is an int to Python, and json.loads reads NaN and Infinity.
    if (
        isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
        or not math.isfinite(expires_at)
        or expires_at <= 0
    ):
        raise ClaimFileError("the claim's expires_at must be a positive unix time")
    return Claim(
        control_token_sha256=control_token_sha256,
        screen_token_sha256=screen_token_sha256,
        expires_at=float(expires_at),
    )


def install_claim(claim: Claim, paths: ClaimPaths) -> None:
    """Admit the claiming user: each token's digest where its reader looks for it. The service's digest is written
    last, so a connector that finds it installed finds the Screen's installed too."""
    write_private_file(
        paths.screen_token_sha256_path,
        (claim.screen_token_sha256 + "\n").encode("ascii"),
    )
    write_private_file(
        paths.control_token_sha256_path,
        (claim.control_token_sha256 + "\n").encode("ascii"),
    )


def _stamp(path: Path) -> _FileStamp | None:
    try:
        status = os.stat(path)
    except FileNotFoundError:
        return None
    return _FileStamp(
        inode=status.st_ino, modified_ns=status.st_mtime_ns, size=status.st_size
    )


def _read_claim(path: Path) -> Claim | None:
    """The claim at ``path``, or None (logged) when it cannot be read or does not validate."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        logger.error("Ignoring the claim at {}: it cannot be read: {}", path, e)
        return None
    try:
        return parse_claim(text)
    except ClaimFileError as e:
        logger.error("Ignoring the claim at {}: {}", path, e)
        return None


def await_claim(
    claim_path: Path, clock: ClockInterface, poll_interval_seconds: float
) -> Claim:
    """Poll until the claim file holds a claim that validates; a file that does not is read again only once it
    changes, so a refused claim is logged once."""
    refused_stamp: _FileStamp | None = None
    claim: Claim | None = None
    while claim is None:
        stamp = _stamp(claim_path)
        if stamp is not None and stamp != refused_stamp:
            claim = _read_claim(claim_path)
            refused_stamp = stamp
        if claim is None:
            clock.pause(poll_interval_seconds)
    return claim


def serve_claim(
    paths: ClaimPaths, clock: ClockInterface, poll_interval_seconds: float
) -> None:
    """Wait for the claim, install it, and return at its expiry. A claim that has already expired is not
    installed: no one is admitted to a session that is over."""
    claim = await_claim(paths.claim_path, clock, poll_interval_seconds)
    if claim.expires_at <= clock.now():
        logger.error(
            "The claim expired at {} before it arrived; ending the sandbox without admitting anyone",
            claim.expires_at,
        )
        return
    install_claim(claim, paths)
    logger.info("Claimed; the session ends at {}", claim.expires_at)
    remaining = claim.expires_at - clock.now()
    while remaining > 0:
        clock.pause(remaining)
        remaining = claim.expires_at - clock.now()
    logger.info("The session expired at {}", claim.expires_at)
