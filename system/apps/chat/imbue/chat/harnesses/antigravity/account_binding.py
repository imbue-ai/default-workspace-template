"""Antigravity's account binding: `HOME`, and the OAuth token link in the agent's relocated home.

An account holds one of two credentials. A Google sign-in is agy's own OAuth token file. A Gemini
API key is a file agy never reads: agy runs on a key only when `GEMINI_API_KEY` is exported and its
`modelProvider` setting is `gemini`, so whatever starts agy on the account passes both
(`gemini_key_cli_env`, `gemini_key_session_settings`). A key can come with an endpoint, a second
file, that its calls go to in place of Google's API. A sign-in outranks a key, so each way of
signing in removes the other's credential. An agent's launch wrapper
(`agent_oom_launch.py`) does the same at every start, finding the account through the token link,
so that link binds an agent whichever credential the account holds.
"""

import os
from pathlib import Path
from typing import Final

from ai_integration.harnesses.antigravity.runner import AGY_GEMINI_API_KEY_FILENAME
from ai_integration.harnesses.antigravity.runner import AGY_GEMINI_BASE_URL_FILENAME
from ai_integration.harnesses.antigravity.runner import AGY_GEMINI_KEY_SETTINGS
from ai_integration.harnesses.antigravity.runner import GEMINI_API_KEY_ENV_VAR
from ai_integration.harnesses.antigravity.runner import GEMINI_BASE_URL_ENV_VAR
from ai_integration.harnesses.antigravity.runner import read_agy_gemini_api_key
from ai_integration.harnesses.antigravity.runner import read_agy_gemini_base_url
from loguru import logger

from imbue.chat.harnesses.account_binding import CredentialLinkAccountBinding
from imbue.mngr_antigravity.antigravity_config import get_antigravity_oauth_token_path

# Kept in sync with `_AGY_HOME_RELATIVE_PATH` in mngr_antigravity's plugin.py, which is
# private there. agy relocates the whole HOME rather than exposing a config-dir override.
_AGY_HOME_RELATIVE_PATH: Final[tuple[str, ...]] = ("plugin", "antigravity", "home")

# Kept in sync with `_ANTIGRAVITY_DISABLE_AUTO_UPDATE_ENV_VAR` in mngr_antigravity's plugin.py,
# which sets it for agents. Without it, the sign-in and even a signed-out `agy models` spawn a
# detached `agy --bg-updater` that replaces the binary they ran from with the latest release,
# so a sign-in would move the image's pinned /usr/local/bin/agy for every agent after it.
_AGY_DISABLE_AUTO_UPDATE_ENV_VAR: Final = "AGY_CLI_DISABLE_AUTO_UPDATE"


def get_agent_agy_home(agent_state_dir: Path) -> Path:
    """The relocated ``HOME`` the agent's agy runs under, which links the OAuth token of its account."""
    return agent_state_dir.joinpath(*_AGY_HOME_RELATIVE_PATH)


def get_agent_account_home(agent_state_dir: Path) -> Path:
    """The account folder the agent's OAuth token links to, or the agent's own home when it links to none.

    The link is what binding writes and a rebind repoints, so it names the account the agent runs as
    now. An agent whose token is missing or a copy rather than a link (agy's copy mode) is its own
    account.
    """
    agent_home = get_agent_agy_home(agent_state_dir)
    token_path = get_antigravity_oauth_token_path(agent_home)
    if not token_path.is_symlink():
        return agent_home
    target = Path(os.readlink(token_path))
    if not target.is_absolute():
        target = token_path.parent / target
    token_relative_parts = get_antigravity_oauth_token_path(Path()).parts
    if target.parts[-len(token_relative_parts) :] != token_relative_parts:
        logger.debug(
            "agy token {} links to {}, which is in no account home; using the agent's own", token_path, target
        )
        return agent_home
    return Path(*target.parts[: -len(token_relative_parts)])


def gemini_api_key_path(account_dir: Path) -> Path:
    """Where an account signed in with a Gemini API key holds it."""
    return account_dir / AGY_GEMINI_API_KEY_FILENAME


def gemini_base_url_path(account_dir: Path) -> Path:
    """Where an account whose Gemini API key goes to an endpoint other than Google's API names it."""
    return account_dir / AGY_GEMINI_BASE_URL_FILENAME


def write_gemini_api_key(account_dir: Path, api_key: str, base_url: str | None) -> None:
    """Put the account on ``api_key``, sent to ``base_url`` or else to Google's API, removing the Google sign-in that would outrank it."""
    path = gemini_api_key_path(account_dir)
    path.write_text(api_key + "\n")
    path.chmod(0o600)
    base_url_path = gemini_base_url_path(account_dir)
    if base_url is None:
        base_url_path.unlink(missing_ok=True)
    else:
        base_url_path.write_text(base_url + "\n")
        base_url_path.chmod(0o600)
    get_antigravity_oauth_token_path(account_dir).unlink(missing_ok=True)


def remove_gemini_api_key(account_dir: Path) -> None:
    """Take the account off its Gemini API key and the endpoint that key went to."""
    gemini_api_key_path(account_dir).unlink(missing_ok=True)
    gemini_base_url_path(account_dir).unlink(missing_ok=True)


def gemini_key_cli_env(account_dir: Path) -> dict[str, str]:
    """The variables that hand agy the Gemini API key the account runs on, and the endpoint it names for that key;
    empty for an account on a Google sign-in."""
    api_key = read_agy_gemini_api_key(account_dir)
    if api_key is None:
        return {}
    base_url = read_agy_gemini_base_url(account_dir)
    return {
        GEMINI_API_KEY_ENV_VAR: api_key.get_secret_value(),
        **({GEMINI_BASE_URL_ENV_VAR: base_url} if base_url is not None else {}),
    }


def gemini_key_session_settings(account_dir: Path) -> dict[str, str]:
    """The `--settings` entries that run agy on the account's Gemini API key; empty for an account on a Google sign-in."""
    return dict(AGY_GEMINI_KEY_SETTINGS) if read_agy_gemini_api_key(account_dir) is not None else {}


class AntigravityAccountBinding(CredentialLinkAccountBinding):
    """Binds agy by repointing the agent's OAuth token at the account's.

    Nothing is seeded: agy has no onboarding dialog to dismiss, and writes its whole credential
    file itself on a successful sign-in.

    The link is made for an account on a Gemini API key too, where it points at a token that is
    not there: it is how the agent's launch finds the account, and so its key.
    """

    def account_env(self, account_dir: Path) -> dict[str, str]:
        # agy has no config-dir override; the home IS the scope.
        return {"HOME": str(account_dir)}

    def cli_env(self, account_dir: Path) -> dict[str, str]:
        return {**self.account_env(account_dir), _AGY_DISABLE_AUTO_UPDATE_ENV_VAR: "true"}

    def account_credential_path(self, account_dir: Path) -> Path:
        return get_antigravity_oauth_token_path(account_dir)

    def credential_paths(self, account_dir: Path) -> tuple[Path, ...]:
        return (self.account_credential_path(account_dir), gemini_api_key_path(account_dir))

    def agent_credential_path(self, agent_state_dir: Path) -> Path:
        return get_antigravity_oauth_token_path(get_agent_agy_home(agent_state_dir))
