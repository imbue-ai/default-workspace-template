"""Tests for how an account is paid for, read from its credential."""

import json
from pathlib import Path

from imbue.chat.account_billing import billing_of_account
from imbue.chat.accounts import Account
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.harnesses.claude.auth import ANTHROPIC_API_KEY_ENV_VAR
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.usage_state import BillingKind


def _add(home: Path, lane: str, display: str) -> Account:
    account_id, _ = mint_account_dir(home)
    return commit_account(account_id, lane, display, home)


def test_a_claude_sign_in_is_a_subscription_and_a_pasted_key_is_billed_per_use(tmp_path: Path) -> None:
    signed_in = _add(tmp_path, "anthropic", "Anthropic")
    assert billing_of_account(signed_in.id, HarnessType.CLAUDE, tmp_path) is BillingKind.SUBSCRIPTION
    keyed = _add(tmp_path, "anthropic", "Anthropic")
    settings = account_dir(keyed.id, tmp_path) / "settings.json"
    settings.write_text(json.dumps({"env": {ANTHROPIC_API_KEY_ENV_VAR: "sk-ant-stand-in"}}))
    assert billing_of_account(keyed.id, HarnessType.CLAUDE, tmp_path) is BillingKind.PER_USE


def test_a_codex_api_key_is_billed_per_use(tmp_path: Path) -> None:
    account = _add(tmp_path, "openai", "OpenAI")
    assert billing_of_account(account.id, HarnessType.CODEX, tmp_path) is BillingKind.SUBSCRIPTION
    (account_dir(account.id, tmp_path) / "auth.json").write_text(json.dumps({"auth_mode": "apikey"}))
    assert billing_of_account(account.id, HarnessType.CODEX, tmp_path) is BillingKind.PER_USE


def test_openrouter_and_pasted_key_lanes_are_billed_per_use(tmp_path: Path) -> None:
    openrouter = _add(tmp_path, "openrouter", "OpenRouter")
    assert billing_of_account(openrouter.id, HarnessType.PI_CODING, tmp_path) is BillingKind.PER_USE
    plan = _add(tmp_path, "opencode-go", "Opencode Go")
    assert billing_of_account(plan.id, HarnessType.PI_CODING, tmp_path) is BillingKind.SUBSCRIPTION


def test_an_unknown_account_has_no_billing(tmp_path: Path) -> None:
    assert billing_of_account("acct-gone", HarnessType.CLAUDE, tmp_path) is None
