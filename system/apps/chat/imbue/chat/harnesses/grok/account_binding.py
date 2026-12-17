"""Grok's account binding: the `GROK_AUTH_PATH` line of the agent's env file, naming the account's `auth.json`."""

import os
from pathlib import Path
from typing import Final

from ai_integration.harnesses.grok.runner import GROK_AUTH_FILENAME
from ai_integration.harnesses.grok.runner import GROK_AUTH_PATH_ENV_VAR
from ai_integration.harnesses.grok.runner import is_ambient_grok_variable

from imbue.chat.harnesses.account_binding import AccountBinding
from imbue.chat.harnesses.account_binding import BindingError
from imbue.chat.harnesses.account_binding import DefaultCreateBinding
from imbue.mngr_grok.grok_config import build_pinned_grok_environment
from imbue.mngr_grok.grok_config import write_pinned_grok_home_config

# Off, `grok login` shows no menu and prints Cursor's sign-in page.
_SIGN_IN_CHOOSER_ENV_VAR: Final = "GROK_SIGN_IN_CHOOSER"
_NO_OPEN_BROWSER_ENV_VAR: Final = "NO_OPEN_BROWSER"


def _auth_path(account_dir: Path) -> Path:
    return account_dir / GROK_AUTH_FILENAME


class GrokAccountBinding(AccountBinding):
    """Binds grok by the credential file it reads, which every agent on an account shares.

    Only `GROK_AUTH_PATH` reaches an agent, so its `GROK_HOME` stays the per-agent home mngr provisions. mngr reads
    the consent answers in the `config.toml` beside that file into each agent it provisions.
    """

    def account_env(self, account_dir: Path) -> dict[str, str]:
        return {GROK_AUTH_PATH_ENV_VAR: str(_auth_path(account_dir))}

    def cli_env(self, account_dir: Path) -> dict[str, str]:
        """The account folder as grok's home, on the isolation pins mngr sets on every grok it runs."""
        return {
            **build_pinned_grok_environment(grok_home=account_dir, is_isolated_from_claude_config=True),
            _SIGN_IN_CHOOSER_ENV_VAR: "false",
            _NO_OPEN_BROWSER_ENV_VAR: "1",
            **self.account_env(account_dir),
        }

    def process_env(self, account_dir: Path) -> dict[str, str]:
        """``cli_env`` over this process's environment, less every variable grok would read in place of the account's."""
        server_environment = {name: value for name, value in os.environ.items() if not is_ambient_grok_variable(name)}
        return {**server_environment, **self.cli_env(account_dir)}

    def credential_paths(self, account_dir: Path) -> tuple[Path, ...]:
        return (_auth_path(account_dir),)

    def seed_account(self, account_dir: Path, work_dir: Path) -> None:
        super().seed_account(account_dir, work_dir)
        write_pinned_grok_home_config(account_dir)

    def create_args(self, account_dir: Path, agent_state_dir: Path) -> list[str]:
        return ["--env", f"{GROK_AUTH_PATH_ENV_VAR}={_auth_path(account_dir)}"]

    def default_create_binding(self, account_dir: Path) -> DefaultCreateBinding:
        return DefaultCreateBinding(
            env=(f"{GROK_AUTH_PATH_ENV_VAR}={_auth_path(account_dir)}",), provision_commands=()
        )

    def rebind_agent(self, account_dir: Path, agent_state_dir: Path) -> None:
        raise BindingError("a grok agent is not rebound in place: its chat moves to a new agent on the other account")
