import base64
import os
import stat
from pathlib import Path

import pytest

from auth_sandbox.errors import MissingMaterialError, SessionError
from auth_sandbox.runtime_files import SandboxPaths
from auth_sandbox.session import (
    SessionSettings,
    install_session,
    is_session_installed,
    parse_session,
    read_session_settings,
)

_KEY = base64.b64encode(bytes(range(32))).decode("ascii")
_OTHER_KEY = base64.b64encode(bytes(range(1, 33))).decode("ascii")
_STATE = b"\x00encrypted browser state"


def _session(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = {
        "latchkey_key": _KEY,
        "browser_state": base64.b64encode(_STATE).decode("ascii"),
        "fingerprint_seed": "host-" + "a" * 32,
        "timezone": "America/Argentina/Buenos_Aires",
    }
    document.update(overrides)
    return document


def test_parse_session_reads_every_field() -> None:
    material = parse_session(_session())
    assert material.latchkey_key.get_secret_value() == _KEY
    assert material.browser_state is not None
    assert material.browser_state.get_secret_value() == _STATE
    assert material.settings == SessionSettings(
        fingerprint_seed="host-" + "a" * 32, timezone="America/Argentina/Buenos_Aires"
    )


def test_parse_session_takes_null_or_absent_optional_fields_and_ignores_unknown_ones() -> (
    None
):
    material = parse_session(
        {"latchkey_key": _KEY, "browser_state": None, "timezone": "", "later": 1}
    )
    assert material.browser_state is None
    assert material.settings == SessionSettings(fingerprint_seed=None, timezone=None)


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ({}, "'latchkey_key' must be a non-empty string"),
        (_session(latchkey_key=None), "'latchkey_key' must be a non-empty string"),
        (_session(latchkey_key="not base64!"), "'latchkey_key' is not base64"),
        (
            _session(latchkey_key=base64.b64encode(b"short").decode()),
            "must be 32 bytes",
        ),
        (_session(browser_state="%%%"), "'browser_state' is not base64"),
        (_session(browser_state=7), "'browser_state' must be a string or null"),
        (
            _session(fingerprint_seed=["host-a"]),
            "'fingerprint_seed' must be a string or null",
        ),
        (_session(fingerprint_seed="s" * 257), "longer than 256 characters"),
        (
            _session(timezone="Europe/Paris\nTILION_SEED=1"),
            "not an IANA zone name",
        ),
        (_session(timezone="../etc"), "not an IANA zone name"),
    ],
)
def test_parse_session_refuses_a_malformed_session_without_quoting_the_key_or_the_state(
    document: dict[str, object], reason: str
) -> None:
    with pytest.raises(SessionError, match=reason) as refused:
        parse_session(document)
    assert _KEY not in str(refused.value)
    assert base64.b64encode(_STATE).decode("ascii") not in str(refused.value)


def test_install_session_writes_the_state_settings_and_key_privately(
    sandbox_paths: SandboxPaths,
) -> None:
    assert is_session_installed(sandbox_paths) is False

    install_session(parse_session(_session()), sandbox_paths)

    assert is_session_installed(sandbox_paths) is True
    assert sandbox_paths.latchkey_key_path.read_text() == _KEY + "\n"
    assert sandbox_paths.latchkey_browser_state_path.read_bytes() == _STATE
    assert read_session_settings(
        sandbox_paths.session_settings_path
    ) == SessionSettings(
        fingerprint_seed="host-" + "a" * 32, timezone="America/Argentina/Buenos_Aires"
    )
    for written in (
        sandbox_paths.latchkey_key_path,
        sandbox_paths.latchkey_browser_state_path,
        sandbox_paths.session_settings_path,
    ):
        assert stat.S_IMODE(os.stat(written).st_mode) == 0o600
    # Each file landed by a rename, which leaves no temporary beside it.
    assert sorted(path.name for path in sandbox_paths.runtime_dir.iterdir()) == [
        "latchkey",
        "latchkey_key",
        "session_settings.json",
    ]


def test_a_session_without_a_browser_state_removes_the_one_before_it(
    sandbox_paths: SandboxPaths,
) -> None:
    install_session(parse_session(_session()), sandbox_paths)
    assert sandbox_paths.latchkey_browser_state_path.is_file()

    install_session(parse_session(_session(browser_state=None)), sandbox_paths)

    assert not sandbox_paths.latchkey_browser_state_path.exists()
    assert sandbox_paths.latchkey_key_path.is_file()


def test_a_session_under_another_key_removes_the_store_the_earlier_key_wrote(
    sandbox_paths: SandboxPaths,
) -> None:
    install_session(parse_session(_session()), sandbox_paths)
    sandbox_paths.latchkey_credentials_store_path.write_text("a store under the key")
    sandbox_paths.latchkey_data_format_version_path.write_text("3")
    (sandbox_paths.latchkey_directory / "config.json").write_text("{}")

    # The same key again keeps what a failed sign-in may have stored under it.
    install_session(parse_session(_session()), sandbox_paths)
    assert sandbox_paths.latchkey_credentials_store_path.is_file()

    install_session(
        parse_session(_session(latchkey_key=_OTHER_KEY, browser_state=None)),
        sandbox_paths,
    )

    assert not sandbox_paths.latchkey_credentials_store_path.exists()
    assert not sandbox_paths.latchkey_data_format_version_path.exists()
    assert not sandbox_paths.latchkey_browser_state_path.exists()
    assert (sandbox_paths.latchkey_directory / "config.json").read_text() == "{}"
    assert sandbox_paths.latchkey_key_path.read_text() == _OTHER_KEY + "\n"


def test_read_session_settings_needs_a_session_and_its_own_shape(
    tmp_path: Path,
) -> None:
    with pytest.raises(MissingMaterialError, match="no session settings"):
        read_session_settings(tmp_path / "session_settings.json")
    (tmp_path / "session_settings.json").write_text('{"timezone": 3}')
    with pytest.raises(SessionError, match="malformed"):
        read_session_settings(tmp_path / "session_settings.json")
