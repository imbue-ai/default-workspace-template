"""Codex's account binding: `CODEX_HOME`, and the `auth.json` link in the agent's codex home."""

import tomllib
from pathlib import Path
from typing import Final

from loguru import logger as _loguru_logger

from imbue.chat.harnesses.account_binding import CredentialLinkAccountBinding
from imbue.mngr_codex.codex_config import get_codex_auth_path
from imbue.mngr_codex.codex_config import get_codex_home

logger = _loguru_logger

# codex keys its secret by a hash of the canonical CODEX_HOME unless the credential store is
# pinned to `file`. Without this pin a sign-in against an account dir can land in an OS
# keyring instead: auth.json is never written, the bind symlink dangles, the chat runs signed
# out -- and `codex login status` scoped to that same dir still reports success, so nothing
# downstream notices. `file` is codex's current default, but `auto` exists and prefers a
# keyring when one is present, so it is pinned explicitly.
_CODEX_CONFIG_TOML: Final = 'cli_auth_credentials_store = "file"\n'
_CODEX_CONFIG_FILENAME: Final = "config.toml"
# codex's own key for where the built-in OpenAI provider's API is.
_CODEX_BASE_URL_KEY: Final = "openai_base_url"


def read_codex_account_base_url(account_dir: Path) -> str | None:
    """The endpoint the account folder's codex config names for its key, else None for OpenAI's own.

    A call that runs codex on the account with its config ignored passes this on itself: a key that is
    only valid at a proxy is refused anywhere else."""
    config_path = account_dir / _CODEX_CONFIG_FILENAME
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        logger.warning("Could not read the codex config {}, so its account is called at OpenAI: {}", config_path, e)
        return None
    base_url = config.get(_CODEX_BASE_URL_KEY)
    return base_url.strip() if isinstance(base_url, str) and base_url.strip() else None


class CodexAccountBinding(CredentialLinkAccountBinding):
    """Binds codex by repointing the agent's `auth.json` at the account's."""

    def account_env(self, account_dir: Path) -> dict[str, str]:
        return {"CODEX_HOME": str(account_dir)}

    def account_credential_path(self, account_dir: Path) -> Path:
        return get_codex_auth_path(account_dir)

    def agent_credential_path(self, agent_state_dir: Path) -> Path:
        return get_codex_auth_path(get_codex_home(agent_state_dir))

    def seed_account(self, account_dir: Path, work_dir: Path) -> None:
        super().seed_account(account_dir, work_dir)
        config = account_dir / _CODEX_CONFIG_FILENAME
        if not config.exists():
            config.write_text(_CODEX_CONFIG_TOML)
