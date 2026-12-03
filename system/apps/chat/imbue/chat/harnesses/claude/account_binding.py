"""Claude's account binding: the `CLAUDE_CONFIG_DIR` line of the agent's env file, and the sessions filed under it."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final

from loguru import logger as _loguru_logger

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.account_binding import AccountBinding
from imbue.chat.harnesses.account_binding import DefaultCreateBinding
from imbue.chat.harnesses.claude.session_files import claude_session_ids
from imbue.chat.harnesses.claude.session_files import move_claude_sessions
from imbue.mngr.utils.file_utils import atomic_write
from imbue.mngr_claude.claude_config import auto_dismiss_claude_dialogs
from imbue.mngr_claude.claude_config import ensure_chat_cancel_tap_keybinding

logger = _loguru_logger

_CONFIG_DIR_ENV_VAR: Final = "CLAUDE_CONFIG_DIR"

CLEANUP_PERIOD_DAYS_KEY: Final = "cleanupPeriodDays"
# Claude Code rejects 0 and documents a large value such as this one for long retention.
SESSION_RETENTION_DAYS: Final = 3650

# mngr's per-agent env file, sourced into the agent's tmux session on every start.
AGENT_ENV_FILENAME: Final = "env"


class ClaudeAccountBinding(AccountBinding):
    """Binds claude by the config dir it runs with, which is also where it files the chat's sessions."""

    def account_env(self, account_dir: Path) -> dict[str, str]:
        return {_CONFIG_DIR_ENV_VAR: str(account_dir)}

    def credential_paths(self, account_dir: Path) -> tuple[Path, ...]:
        # The `env` block of settings.json that a pasted credential is written to, and what
        # `claude auth login` / `setup-token` write themselves.
        return (account_dir / "settings.json", account_dir / ".credentials.json")

    def seed_account(self, account_dir: Path, work_dir: Path) -> None:
        super().seed_account(account_dir, work_dir)
        # With CLAUDE_CONFIG_DIR set, claude reads its global config from INSIDE the dir
        # rather than from ~/.claude.json beside it, so a fresh account folder starts with
        # no onboarding state at all and boots into the theme/trust dialogs.
        auto_dismiss_claude_dialogs(account_dir / ".claude.json", work_dir)
        # Same story for the meta+q interrupt chord: mngr writes it into the shared dir, so
        # a pinned agent would silently lose its native stop and fall back to a kill.
        ensure_chat_cancel_tap_keybinding(account_dir / "keybindings.json")

    def ensure_account_settings(self, account_dir: Path) -> None:
        """Keep claude from deleting the chats' session files.

        Every claude that starts under the account (any chat's agent, and any bare `claude -p` a
        skill or app runs) sweeps the account's `projects/` tree and deletes each session file it
        has not written to in `cleanupPeriodDays` days, 30 unless set. Those files are the only
        transcript the chat app reads, and the only thing `claude --resume` can continue, so a chat
        idle past that period opens empty and its agent restarts with no memory of it. The key goes
        in the account's own settings.json because that is the one file every one of those
        processes reads: a bare `claude -p` from outside the workspace sees no project settings.
        """
        settings_path = account_dir / "settings.json"
        settings = _read_settings_object(settings_path)
        if settings is None or CLEANUP_PERIOD_DAYS_KEY in settings:
            return
        settings[CLEANUP_PERIOD_DAYS_KEY] = SESSION_RETENTION_DAYS
        atomic_write(settings_path, json.dumps(settings, indent=2) + "\n")
        logger.info("Set {} to {} in {}", CLEANUP_PERIOD_DAYS_KEY, SESSION_RETENTION_DAYS, settings_path)

    def create_args(self, account_dir: Path, agent_state_dir: Path) -> list[str]:
        # This export is load-bearing beyond the agent itself. mngr sources an agent's env
        # file into every process in its tmux session, and propagates CLAUDE_CONFIG_DIR to a
        # child agent when the spawning shell already has it -- so a worker created from
        # inside this chat (`/launch-task`) runs on this same account, and so does any skill
        # script that shells claude. Binding claude some other way would silently sign every
        # worker out. See `binding_test.py`.
        return ["--env", f"{_CONFIG_DIR_ENV_VAR}={account_dir}"]

    def default_create_binding(self, account_dir: Path) -> DefaultCreateBinding:
        return DefaultCreateBinding(
            env=tuple(f"{name}={value}" for name, value in self.account_env(account_dir).items()),
            provision_commands=(),
        )

    def rebind_agent(self, account_dir: Path, agent_state_dir: Path) -> None:
        # mngr sources the env file on every start and never rewrites it.
        _rewrite_env_var(agent_state_dir / AGENT_ENV_FILENAME, _CONFIG_DIR_ENV_VAR, str(account_dir))

    def move_sessions(
        self,
        agent_info: AgentInfo,
        recorded_sessions_dir: Path | None,
        target_account_dir: Path,
        record_sessions_dir: Callable[[Path], None],
    ) -> None:
        """Carry the agent's sessions to the new account's tree (``session_files``), recording where they are.

        The files are looked for under the dir recorded for the rebind (the one the agent ran
        under before, read off the env file before the env line first changes) and under the
        env file's current dir: a resume can find the env rewritten before the move ran, and a
        retry on another account finds the files under the account the failed attempt moved them
        to. The target is recorded once they have moved, so the next attempt looks there.
        """
        recorded = recorded_sessions_dir
        if recorded is None:
            recorded = agent_info.claude_config_dir
            record_sessions_dir(recorded)
        session_ids = claude_session_ids(agent_info.agent_state_dir, agent_info.id)
        for source_dir in dict.fromkeys((recorded, agent_info.claude_config_dir)):
            moved = move_claude_sessions(session_ids, source_dir, target_account_dir)
            if moved:
                logger.info(
                    "Moved {} session file(s) of agent {} to {}", len(moved), agent_info.id, target_account_dir
                )
        if recorded != target_account_dir:
            record_sessions_dir(target_account_dir)


def _read_settings_object(settings_path: Path) -> dict[str, Any] | None:
    """An account's settings.json as a dict (empty when there is none), or None when it cannot be safely rewritten."""
    if not settings_path.exists():
        return {}
    try:
        settings = json.loads(settings_path.read_text())
    # ValueError covers both a JSONDecodeError and the UnicodeDecodeError of bytes that are not UTF-8.
    except (OSError, ValueError) as e:
        logger.warning("Leaving unreadable settings.json at {} alone: {}", settings_path, e)
        return None
    if not isinstance(settings, dict):
        logger.warning("Leaving non-object settings.json at {} alone", settings_path)
        return None
    return settings


def _rewrite_env_var(env_path: Path, key: str, value: str) -> None:
    """Set one ``KEY=VALUE`` line in an env file mngr wrote, keeping every other line as it is."""
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    kept = [line for line in lines if not line.startswith(f"{key}=")]
    # mngr's own quoting rule for the values it writes.
    is_quoted = any(character in value for character in (" ", '"', "'", "\n"))
    written = '"' + value.replace('"', '\\"') + '"' if is_quoted else value
    temp_path = env_path.with_name(f"{env_path.name}.rebind-tmp")
    temp_path.write_text("\n".join([*kept, f"{key}={written}"]) + "\n")
    if env_path.exists():
        temp_path.chmod(env_path.stat().st_mode & 0o777)
    os.replace(temp_path, env_path)
