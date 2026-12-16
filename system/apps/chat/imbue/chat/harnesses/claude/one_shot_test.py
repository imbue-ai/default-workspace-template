import json
from pathlib import Path

import pytest
from ai_integration.errors import AICallError
from ai_integration.errors import ProviderAuthError
from ai_integration.errors import ProviderTimeoutError
from ai_integration.errors import ProviderUsageLimitError

from imbue.chat.harnesses.claude.one_shot import ClaudeOneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.testing import put_stand_in_cli_on_path

_SUCCESS_RESULT = json.dumps(
    {"type": "result", "subtype": "success", "is_error": False, "result": "Rome trip: plan", "total_cost_usd": 0.001}
)


def _name_a_chat(account_dir: Path) -> str:
    """The call chat naming makes: the small tier, with no thinking."""
    return ClaudeOneShotCompletion().complete(
        account_dir,
        "Name this chat.",
        "Plan Rome",
        model_tier=OneShotModelTier.SMALL,
        thinking_token_allowance=None,
        timeout_seconds=60.0,
    )


def test_complete_answers_on_haiku_when_the_account_has_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", f"echo '{_SUCCESS_RESULT}'", monkeypatch)

    answer = _name_a_chat(tmp_path / "account")

    assert answer == "Rome trip: plan"
    assert "--model haiku" in log_path.read_text()
    assert len(log_path.read_text().splitlines()) == 1


def test_complete_sends_the_prompt_on_stdin_and_the_instructions_in_a_file_with_no_tools_and_no_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = (
        "while [ $# -gt 0 ]; do\n"
        f'  if [ "$1" = "--system-prompt-file" ]; then cp "$2" "{tmp_path}/system-prompt.txt"; fi\n'
        "  shift\n"
        "done\n"
        f'cat > "{tmp_path}/stdin.txt"\n'
        f"echo '{_SUCCESS_RESULT}'"
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", body, monkeypatch)

    _name_a_chat(tmp_path / "account")

    assert (tmp_path / "system-prompt.txt").read_text() == "Name this chat."
    assert (tmp_path / "stdin.txt").read_text() == "Plan Rome"
    argv = log_path.read_text()
    assert argv.startswith("-p --output-format json --system-prompt-file ")
    assert argv.endswith(" --model haiku --tools  --no-session-persistence\n")


def test_complete_runs_on_the_chats_account_not_the_servers_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in {
        "ANTHROPIC_API_KEY": "server-key-5813",
        "ANTHROPIC_AUTH_TOKEN": "server-auth-5813",
        "ANTHROPIC_BASE_URL": "https://proxy.example",
        "CLAUDE_CODE_OAUTH_TOKEN": "server-token-5813",
        "MAIN_CLAUDE_SESSION_ID": "session-5813",
        "MNGR_AGENT_NAME": "Chat-4",
        "MNGR_AGENT_STATE_DIR": "/agents/chat-4",
        "MNGR_HOST_DIR": "/host",
        "CLAUDE_CONFIG_DIR": "/somewhere/else",
        "MAX_THINKING_TOKENS": "31999",
    }.items():
        monkeypatch.setenv(name, value)
    env_path = tmp_path / "env.txt"
    put_stand_in_cli_on_path(tmp_path, "claude", f"env > \"{env_path}\"\necho '{_SUCCESS_RESULT}'", monkeypatch)

    _name_a_chat(tmp_path / "account")

    env = dict(line.split("=", 1) for line in env_path.read_text().splitlines() if "=" in line)
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "account")
    assert env["MAX_THINKING_TOKENS"] == "0"
    assert {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "MAIN_CLAUDE_SESSION_ID",
        "MNGR_AGENT_NAME",
        "MNGR_AGENT_STATE_DIR",
        "MNGR_HOST_DIR",
    } & set(env) == set()


def test_complete_moves_down_the_preference_list_to_the_accounts_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    body = (
        'case " $* " in *" --model "*) echo "There\'s an issue with the selected model" >&2; exit 1;; esac\n'
        f"echo '{_SUCCESS_RESULT}'"
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", body, monkeypatch)

    answer = _name_a_chat(tmp_path / "account")

    assert answer == "Rome trip: plan"
    calls = log_path.read_text().splitlines()
    assert ["--model haiku" in calls[0], "--model" in calls[1]] == [True, False]
    assert len(calls) == 2
    assert [record for record in loguru_records if record.startswith("INFO One-shot completion on")] == [
        "INFO One-shot completion on haiku failed: claude -p exited 1: There's an issue with the selected model"
    ]


def test_complete_raises_with_every_models_failure_when_none_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_path = put_stand_in_cli_on_path(
        tmp_path, "claude", "echo 'API Error: 529 Overloaded' >&2; exit 1", monkeypatch
    )

    with pytest.raises(AICallError, match="haiku: .*default model: .*529 Overloaded"):
        _name_a_chat(tmp_path / "account")

    assert len(log_path.read_text().splitlines()) == 2


# What claude -p prints for a plan at its usage limit (2.1.328): an error result on stdout, nothing on stderr.
_USAGE_LIMIT_RESULT = json.dumps(
    {
        "type": "result",
        "subtype": "success",
        "is_error": True,
        "api_error_status": 429,
        "api_error": "usage_limit_reached",
        "result": "You've hit your 5-hour limit · resets 1:50pm (America/Los_Angeles)",
        "total_cost_usd": 0,
    }
)


@pytest.mark.parametrize(
    ("body", "raised"),
    [
        pytest.param('cat "$STUB_RESULT_PATH"; exit 1', ProviderUsageLimitError, id="usage-limit"),
        pytest.param("echo 'Not logged in' >&2; exit 1", ProviderAuthError, id="signed-out"),
    ],
)
def test_a_failure_the_account_itself_causes_is_raised_without_asking_another_model(
    body: str, raised: type[AICallError], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account's default model would fail the same way, so asking it only makes the caller wait."""
    result_path = tmp_path / "result.json"
    result_path.write_text(_USAGE_LIMIT_RESULT)
    monkeypatch.setenv("STUB_RESULT_PATH", str(result_path))
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", body, monkeypatch)

    with pytest.raises(raised):
        _name_a_chat(tmp_path / "account")

    assert len(log_path.read_text().splitlines()) == 1


def test_complete_raises_for_an_error_result_on_every_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    error_result = json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True})
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", f"echo '{error_result}'", monkeypatch)

    with pytest.raises(AICallError, match="haiku: .*error result.*default model: .*error result"):
        _name_a_chat(tmp_path / "account")

    assert len(log_path.read_text().splitlines()) == 2


def test_complete_raises_with_every_models_failure_when_claude_is_not_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_bin_dir = tmp_path / "empty-bin"
    empty_bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin_dir))

    with pytest.raises(AICallError, match="haiku: could not start claude: .*default model: could not start claude"):
        _name_a_chat(tmp_path / "account")


@pytest.mark.flaky
def test_complete_gives_up_at_the_callers_timeout_without_asking_another_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", "exec sleep 30", monkeypatch)

    with pytest.raises(ProviderTimeoutError, match="within 1s"):
        ClaudeOneShotCompletion().complete(
            tmp_path / "account",
            "Name this chat.",
            "Plan Rome",
            model_tier=OneShotModelTier.SMALL,
            thinking_token_allowance=None,
            timeout_seconds=1.0,
        )

    assert len(log_path.read_text().splitlines()) == 1


def test_complete_answers_on_sonnet_for_the_medium_tier_with_the_thinking_allowance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = f'echo "thinking=$MAX_THINKING_TOKENS" >> "{tmp_path}/thinking.log"\necho \'{_SUCCESS_RESULT}\''
    log_path = put_stand_in_cli_on_path(tmp_path, "claude", body, monkeypatch)

    answer = ClaudeOneShotCompletion().complete(
        tmp_path / "account",
        "Suggest replies.",
        "Plan Rome",
        model_tier=OneShotModelTier.MEDIUM,
        thinking_token_allowance=4000,
        timeout_seconds=120.0,
    )

    assert answer == "Rome trip: plan"
    assert "--model sonnet" in log_path.read_text()
    assert (tmp_path / "thinking.log").read_text() == "thinking=4000\n"
