import json
from pathlib import Path
from typing import Final

import pytest

from imbue.chat.harnesses.grok.one_shot import GrokOneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.testing import put_stand_in_cli_on_path

# Fields of the object grok 2.0.13 printed for a `grok -p --output-format json` run that answered.
_SUCCESS_RESULT: Final = json.dumps(
    {"stopReason": "end_turn", "type": "result", "subtype": "success", "is_error": False, "result": "Rome trip"}
)


def _name_a_chat(account_dir: Path) -> str:
    """The call chat naming makes: the small tier, with no thinking."""
    return GrokOneShotCompletion().complete(
        account_dir,
        "Name this chat.",
        "Plan Rome",
        model_tier=OneShotModelTier.SMALL,
        thinking_token_allowance=None,
        timeout_seconds=60.0,
    )


def test_complete_runs_on_the_accounts_credential_and_config_from_a_home_it_removes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    (account_dir / "config.toml").write_text('[models]\ndefault = "grok-build"\n')
    monkeypatch.setenv("XAI_API_KEY", "the-servers-own")
    seen_path = tmp_path / "seen.txt"
    body = (
        f'{{ echo "home=$GROK_HOME"; echo "auth=$GROK_AUTH_PATH"; echo "key=${{XAI_API_KEY-unset}}"; '
        f'echo "files=$(ls -A)"; echo "prompt=$(cat)"; }} > "{seen_path}"\n'
        f'cp "$GROK_HOME/config.toml" "{tmp_path}/seen_config.toml"\n'
        'mkdir -p "$GROK_HOME/sessions/00c65de4"\n'
        f"echo '{_SUCCESS_RESULT}'"
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "grok", body, monkeypatch)

    answer = _name_a_chat(account_dir)

    assert answer == "Rome trip"
    seen = dict(line.split("=", 1) for line in seen_path.read_text().splitlines() if "=" in line)
    assert seen["auth"] == str(account_dir / "auth.json")
    assert seen["key"] == "unset"
    assert seen["files"] == ""
    assert (tmp_path / "seen_config.toml").read_text() == '[models]\ndefault = "grok-build"\n'
    assert seen["prompt"] == "Plan Rome"
    assert not Path(seen["home"]).exists()
    assert sorted(path.name for path in account_dir.iterdir()) == ["config.toml"]
    assert len(log_path.read_text().splitlines()) == 1
