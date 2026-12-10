"""Antigravity's account binding: `HOME`, and the OAuth token link in the agent's relocated home."""

import os
from pathlib import Path
from typing import Final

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


class AntigravityAccountBinding(CredentialLinkAccountBinding):
    """Binds agy by repointing the agent's OAuth token at the account's.

    Nothing is seeded: agy has no onboarding dialog to dismiss, and writes its whole credential
    file itself on a successful sign-in.
    """

    def account_env(self, account_dir: Path) -> dict[str, str]:
        # agy has no config-dir override; the home IS the scope.
        return {"HOME": str(account_dir)}

    def cli_env(self, account_dir: Path) -> dict[str, str]:
        return {**self.account_env(account_dir), _AGY_DISABLE_AUTO_UPDATE_ENV_VAR: "true"}

    def account_credential_path(self, account_dir: Path) -> Path:
        return get_antigravity_oauth_token_path(account_dir)

    def agent_credential_path(self, agent_state_dir: Path) -> Path:
        return get_antigravity_oauth_token_path(get_agent_agy_home(agent_state_dir))
