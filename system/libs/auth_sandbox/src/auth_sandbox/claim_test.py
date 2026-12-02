import json
import os
import stat
from pathlib import Path

import pytest
from loguru import logger

from auth_sandbox.claim import (
    Claim,
    ClaimPaths,
    parse_claim,
    serve_claim,
)
from auth_sandbox.errors import ClaimFileError
from auth_sandbox.mock_latchkey_test import (
    FakeClock,
    ScheduledWrite,
)

_CONTROL_DIGEST = "fedcba9876543210" * 4
_DIGEST = "0123456789abcdef" * 4
_START = 1_000_000.0


def _claim_text(**overrides: object) -> str:
    document: dict[str, object] = {
        "control_token_sha256": _CONTROL_DIGEST,
        "screen_token_sha256": _DIGEST,
        "expires_at": int(_START + 600),
    }
    document.update(overrides)
    return json.dumps(document)


def _paths(tmp_path: Path) -> ClaimPaths:
    (tmp_path / "run").mkdir()
    return ClaimPaths(
        claim_path=tmp_path / "auth-sandbox-claim.json",
        control_token_sha256_path=tmp_path / "run" / "control_token_sha256",
        screen_token_sha256_path=tmp_path / "run" / "screen_token_sha256",
    )


def _errors_logged() -> tuple[list[str], int]:
    errors: list[str] = []
    return errors, logger.add(
        lambda message: errors.append(message.record["message"]), level="ERROR"
    )


def test_parse_claim_reads_the_three_fields_and_ignores_any_other() -> None:
    assert parse_claim(_claim_text(authorized_key="ssh-ed25519 AAAA")) == Claim(
        control_token_sha256=_CONTROL_DIGEST,
        screen_token_sha256=_DIGEST,
        expires_at=_START + 600,
    )
    assert parse_claim(_claim_text(expires_at=1.5)).expires_at == 1.5


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("{", "not valid JSON"),
        ("[]", "must hold a JSON object"),
        (
            _claim_text(control_token_sha256=None),
            "control_token_sha256 must be 64 lower-case hex digits",
        ),
        (
            _claim_text(control_token_sha256=_CONTROL_DIGEST + "\n"),
            "control_token_sha256 must be 64 lower-case hex digits",
        ),
        (
            _claim_text(control_token_sha256="a-token-not-its-digest"),
            "control_token_sha256 must be 64 lower-case hex digits",
        ),
        (
            _claim_text(screen_token_sha256=_DIGEST.upper()),
            "screen_token_sha256 must be 64 lower-case hex digits",
        ),
        (
            _claim_text(screen_token_sha256=_DIGEST[:-1]),
            "screen_token_sha256 must be 64 lower-case hex digits",
        ),
        (
            _claim_text(screen_token_sha256=None),
            "screen_token_sha256 must be 64 lower-case hex digits",
        ),
        (_claim_text(expires_at=True), "positive unix time"),
        (_claim_text(expires_at="1700000000"), "positive unix time"),
        (_claim_text(expires_at=0), "positive unix time"),
        (_claim_text(expires_at=None), "positive unix time"),
        (_claim_text().replace(str(int(_START + 600)), "NaN"), "positive unix time"),
    ],
)
def test_parse_claim_refuses_a_malformed_claim(text: str, reason: str) -> None:
    with pytest.raises(ClaimFileError, match=reason):
        parse_claim(text)


def test_serve_claim_waits_for_the_claim_installs_it_privately_and_returns_at_its_expiry(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    clock = FakeClock(
        current=_START,
        scheduled=[
            ScheduledWrite(at=_START + 30, path=paths.claim_path, text=_claim_text())
        ],
    )

    serve_claim(paths, clock, 0.25)

    assert paths.control_token_sha256_path.read_text() == _CONTROL_DIGEST + "\n"
    assert paths.screen_token_sha256_path.read_text() == _DIGEST + "\n"
    for installed in (paths.control_token_sha256_path, paths.screen_token_sha256_path):
        assert stat.S_IMODE(os.stat(installed).st_mode) == 0o600
    # Polled every quarter second until the claim, then one wait to the expiry and no further.
    assert clock.pauses[:120] == [0.25] * 120
    assert clock.pauses[120:] == [570.0]
    assert clock.current == _START + 600
    # Each digest landed by a rename, which leaves no temporary beside it.
    assert sorted(
        path.name for path in paths.control_token_sha256_path.parent.iterdir()
    ) == ["control_token_sha256", "screen_token_sha256"]


def test_a_refused_claim_is_logged_once_and_a_rewritten_valid_one_is_installed(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    paths.claim_path.write_text(_claim_text(screen_token_sha256="not-a-digest"))
    # One watcher sees the refused file, polls it unchanged, then sees the connector's rewrite.
    clock = FakeClock(
        current=_START,
        scheduled=[
            ScheduledWrite(at=_START + 30, path=paths.claim_path, text=_claim_text())
        ],
    )
    errors, handle = _errors_logged()
    try:
        serve_claim(paths, clock, 0.25)
    finally:
        logger.remove(handle)
    assert len(errors) == 1
    assert "64 lower-case hex digits" in errors[0]
    assert paths.control_token_sha256_path.read_text() == _CONTROL_DIGEST + "\n"
    assert paths.screen_token_sha256_path.read_text() == _DIGEST + "\n"
    assert clock.pauses[:120] == [0.25] * 120
    assert clock.pauses[120:] == [570.0]


def test_a_claim_that_arrives_already_expired_admits_no_one(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.claim_path.write_text(_claim_text(expires_at=int(_START - 1)))
    clock = FakeClock(current=_START)
    errors, handle = _errors_logged()
    try:
        serve_claim(paths, clock, 0.25)
    finally:
        logger.remove(handle)
    assert not paths.control_token_sha256_path.exists()
    assert not paths.screen_token_sha256_path.exists()
    assert clock.pauses == []
    assert len(errors) == 1
    assert "before it arrived" in errors[0]
