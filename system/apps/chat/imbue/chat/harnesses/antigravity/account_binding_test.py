"""An Antigravity account's two credentials: agy's own Google sign-in, and a Gemini API key the chat app keeps."""

from pathlib import Path

import pytest
from ai_integration.testing import write_agy_sign_in

from imbue.chat.harnesses.antigravity.account_binding import AntigravityAccountBinding
from imbue.chat.harnesses.antigravity.account_binding import gemini_api_key_path
from imbue.chat.harnesses.antigravity.account_binding import gemini_base_url_path
from imbue.chat.harnesses.antigravity.account_binding import gemini_key_cli_env
from imbue.chat.harnesses.antigravity.account_binding import gemini_key_session_settings
from imbue.chat.harnesses.antigravity.account_binding import get_agent_account_home
from imbue.chat.harnesses.antigravity.account_binding import remove_gemini_api_key
from imbue.chat.harnesses.antigravity.account_binding import write_gemini_api_key

_KEY = "AIzaSyD-test-key-4c81e2"


def test_an_account_names_its_sign_in_and_its_key_as_its_credentials(tmp_path: Path) -> None:
    token = AntigravityAccountBinding().account_credential_path(tmp_path)

    assert AntigravityAccountBinding().credential_paths(tmp_path) == (token, tmp_path / "gemini_api_key")
    assert gemini_api_key_path(tmp_path) == tmp_path / "gemini_api_key"
    assert gemini_base_url_path(tmp_path) == tmp_path / "gemini_base_url"


def test_a_key_is_written_private_and_takes_the_place_of_a_google_sign_in(tmp_path: Path) -> None:
    """The template runs agy on a sign-in whenever an account holds one, so a key written beside one would never be used."""
    token = write_agy_sign_in(tmp_path)

    write_gemini_api_key(tmp_path, _KEY, None)

    key_file = gemini_api_key_path(tmp_path)
    assert key_file.read_text() == f"{_KEY}\n"
    assert key_file.stat().st_mode & 0o777 == 0o600
    assert not token.exists()


def test_a_key_with_an_endpoint_is_written_with_it_and_a_key_without_one_removes_it(tmp_path: Path) -> None:
    """A key that goes to Google's API must not inherit the endpoint of the key it replaces."""
    write_gemini_api_key(tmp_path, _KEY, "http://127.0.0.1:4000")

    endpoint_file = gemini_base_url_path(tmp_path)
    assert endpoint_file.read_text() == "http://127.0.0.1:4000\n"
    assert endpoint_file.stat().st_mode & 0o777 == 0o600

    write_gemini_api_key(tmp_path, _KEY, None)

    assert not endpoint_file.exists()
    assert gemini_api_key_path(tmp_path).read_text() == f"{_KEY}\n"


def test_removing_a_key_removes_its_endpoint_too(tmp_path: Path) -> None:
    write_gemini_api_key(tmp_path, _KEY, "http://127.0.0.1:4000")

    remove_gemini_api_key(tmp_path)

    assert not gemini_api_key_path(tmp_path).exists()
    assert not gemini_base_url_path(tmp_path).exists()


def test_a_key_is_written_into_an_account_with_no_credential(tmp_path: Path) -> None:
    write_gemini_api_key(tmp_path, _KEY, None)

    assert gemini_api_key_path(tmp_path).read_text() == f"{_KEY}\n"
    assert not AntigravityAccountBinding().account_credential_path(tmp_path).exists()


def test_an_account_on_a_key_runs_agy_with_the_key_and_the_gemini_provider(tmp_path: Path) -> None:
    write_gemini_api_key(tmp_path, _KEY, None)

    assert gemini_key_cli_env(tmp_path) == {"GEMINI_API_KEY": _KEY}
    assert gemini_key_session_settings(tmp_path) == {"modelProvider": "gemini"}


def test_an_account_on_a_key_that_names_an_endpoint_runs_agy_pointed_at_it(tmp_path: Path) -> None:
    write_gemini_api_key(tmp_path, _KEY, "http://127.0.0.1:4000")

    assert gemini_key_cli_env(tmp_path) == {"GEMINI_API_KEY": _KEY, "GOOGLE_GEMINI_BASE_URL": "http://127.0.0.1:4000"}


@pytest.mark.parametrize(
    ("key_file_text", "has_token"),
    [
        pytest.param(None, False, id="no-credential"),
        pytest.param(None, True, id="google-sign-in"),
        pytest.param(f"{_KEY}\n", True, id="google-sign-in-beside-a-key"),
        pytest.param("  \n", False, id="blank-key-file"),
    ],
)
def test_an_account_not_on_a_key_runs_agy_as_it_is(tmp_path: Path, key_file_text: str | None, has_token: bool) -> None:
    """A Google sign-in outranks a key the folder still holds, and an empty key file is no key."""
    if key_file_text is not None:
        gemini_api_key_path(tmp_path).write_text(key_file_text)
    if has_token:
        write_agy_sign_in(tmp_path)

    assert gemini_key_cli_env(tmp_path) == {}
    assert gemini_key_session_settings(tmp_path) == {}


def test_an_agent_bound_to_an_account_on_a_key_finds_that_account(tmp_path: Path) -> None:
    """The agent's token link points at a token a key account does not have; the link still names the account."""
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    write_gemini_api_key(account_dir, _KEY, None)
    state_dir = tmp_path / "agent-state"

    AntigravityAccountBinding().rebind_agent(account_dir, state_dir)

    assert get_agent_account_home(state_dir) == account_dir
