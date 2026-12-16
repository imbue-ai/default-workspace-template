"""How an agent's account is paid for: billed for what it uses, or a subscription.

The usage card shows what a chat has cost only on an account billed for what it uses; on a subscription
the plan's limits are what matter. The answer comes from the account's credential, as the sign-in that made
it left it: an API key pasted into claude or codex is billed per use, as are the OpenRouter and API-key
lanes pi runs on; a claude or codex sign-in, and every other lane, is a subscription.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

from loguru import logger

from imbue.chat import accounts
from imbue.chat.harnesses.claude.auth import ANTHROPIC_API_KEY_ENV_VAR
from imbue.chat.harnesses.claude.auth import read_managed_auth_env
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.usage_state import BillingKind

# The lanes whose accounts are always a key billed per use: OpenRouter's credits and the pasted-key lane.
_PER_USE_LANES: Final[frozenset[str]] = frozenset({"openrouter", "api-key"})


def _codex_uses_api_key(account_folder: Path) -> bool:
    path = account_folder / "auth.json"
    try:
        auth = json.loads(path.read_text())
    except FileNotFoundError:
        return False
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("Could not read codex's {}: {}", path, error)
        return False
    return isinstance(auth, dict) and auth.get("auth_mode") == "apikey"


def billing_of_account(account_id: str, harness: HarnessType, home: Path | None = None) -> BillingKind | None:
    """How the account is paid for; None when the workspace no longer knows the account."""
    try:
        account = accounts.resolve_account(account_id, home)
    except accounts.AccountError:
        return None
    if account.lane in _PER_USE_LANES:
        return BillingKind.PER_USE
    folder = accounts.account_dir(account.id, home)
    if harness is HarnessType.CLAUDE:
        is_key = ANTHROPIC_API_KEY_ENV_VAR in read_managed_auth_env(settings_path_override=folder / "settings.json")
        return BillingKind.PER_USE if is_key else BillingKind.SUBSCRIPTION
    if harness is HarnessType.CODEX:
        return BillingKind.PER_USE if _codex_uses_api_key(folder) else BillingKind.SUBSCRIPTION
    return BillingKind.SUBSCRIPTION
