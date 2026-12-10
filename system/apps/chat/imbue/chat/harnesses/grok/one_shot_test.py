import json
from pathlib import Path
from typing import Final

import pytest

from imbue.chat.harnesses.grok.one_shot import GrokOneShotCompletion
from imbue.chat.harnesses.grok.one_shot import grok_one_shot_argv
from imbue.chat.harnesses.grok.one_shot import parse_grok_print_result
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.testing import put_stand_in_cli_on_path

# Fields of the object grok 2.0.13 printed for a `grok -p --output-format json` run that answered.
_SUCCESS_RESULT: Final = json.dumps(
    {"stopReason": "end_turn", "type": "result", "subtype": "success", "is_error": False, "result": "Rome trip"}
)


def test_grok_one_shot_argv_reads_the_prompt_from_stdin_with_no_tools_for_one_turn() -> None:
    argv = grok_one_shot_argv("Name this chat.")

    assert argv == [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--system-prompt-override",
        "Name this chat.",
        "--verbatim",
        "--tools",
        "CallMcpTool",
        "--disallowed-tools",
        "CallMcpTool,GetMcpTools,ListMcpResources,FetchMcpResource",
        "--disable-web-search",
        "--max-turns",
        "1",
    ]


def _name_a_chat(account_dir: Path, timeout_seconds: float = 60.0) -> str:
    """The call chat naming makes: the small tier, with no thinking."""
    return GrokOneShotCompletion().complete(
        account_dir,
        "Name this chat.",
        "Plan Rome",
        model_tier=OneShotModelTier.SMALL,
        thinking_token_allowance=None,
        timeout_seconds=timeout_seconds,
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


def test_complete_raises_with_grok_s_reason_when_it_exits_non_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_stand_in_cli_on_path(tmp_path, "grok", "cat > /dev/null; echo 'Error: not signed in' >&2; exit 1", monkeypatch)

    with pytest.raises(OneShotCompletionError, match="exited 1: Error: not signed in"):
        _name_a_chat(tmp_path / "account")


def test_complete_gives_up_at_the_callers_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put_stand_in_cli_on_path(tmp_path, "grok", "exec sleep 30", monkeypatch)

    with pytest.raises(OneShotCompletionTimeoutError, match="within 1s"):
        _name_a_chat(tmp_path / "account", timeout_seconds=1.0)


def test_parse_grok_print_result_returns_the_answer_text() -> None:
    assert parse_grok_print_result(_SUCCESS_RESULT) == "Rome trip"


@pytest.mark.parametrize(
    "stdout",
    [
        "not json",
        # A turn that ended on a tool call at the turn limit, as grok 2.0.13 printed it.
        json.dumps({"stopReason": "cancelled", "type": "result", "subtype": "error", "is_error": True, "result": ""}),
        # grok reports a turn cut off at the token limit, or refused, as a success subtype.
        json.dumps(
            {"stopReason": "max_tokens", "type": "result", "subtype": "success", "is_error": False, "result": "Rome"}
        ),
        # A run grok marks an error, whatever its stop reason.
        json.dumps(
            {"stopReason": "end_turn", "type": "result", "subtype": "error", "is_error": True, "result": "Rome"}
        ),
        json.dumps({"stopReason": "end_turn", "type": "result", "subtype": "success", "is_error": False}),
    ],
)
def test_parse_grok_print_result_raises_for_an_unfinished_error_or_unreadable_result(stdout: str) -> None:
    with pytest.raises(OneShotCompletionError):
        parse_grok_print_result(stdout)
