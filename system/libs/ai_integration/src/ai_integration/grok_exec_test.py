import json
from pathlib import Path

import pytest

from ai_integration.data_types import AIUsage
from ai_integration.errors import ProviderCallError
from ai_integration.grok_exec import (
    grok_completion_argv,
    grok_environment,
    grok_task_argv,
    parse_grok_output,
    seed_grok_home,
)

# Fields of the object grok 2.0.15 printed for a `grok -p --output-format json` run that answered.
_SUCCESS_RESULT = {
    "text": "Rome trip",
    "stopReason": "end_turn",
    "sessionId": "365608ee-bd89-41a1-912d-168cb64de33f",
    "usage": {
        "input_tokens": 5626,
        "cache_read_input_tokens": 1152,
        "cache_creation_input_tokens": 0,
        "output_tokens": 1245,
        "reasoning_tokens": 580,
        "total_tokens": 8023,
    },
    "num_turns": 1,
    "modelUsage": {"grok-4.7": {"inputTokens": 5626, "outputTokens": 1245}},
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "Rome trip",
}


def _result(**overrides: object) -> str:
    return json.dumps({**_SUCCESS_RESULT, **overrides})


def test_completion_argv_runs_one_turn_with_no_tools_and_the_system_prompt() -> None:
    argv = grok_completion_argv(system="Name this chat.", model=None)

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


def test_task_argv_approves_every_tool() -> None:
    assert grok_task_argv(model=None) == [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--always-approve",
    ]


@pytest.mark.parametrize("is_task", [False, True], ids=["completion", "task"])
def test_argv_names_the_model_only_when_given(is_task: bool) -> None:
    def argv(model: str | None) -> list[str]:
        if is_task:
            return grok_task_argv(model=model)
        return grok_completion_argv(system="Answer briefly.", model=model)

    assert argv("grok-4.6")[-2:] == ["--model", "grok-4.6"]
    assert "--model" not in argv(None)


def test_environment_runs_grok_on_its_home_and_the_accounts_sign_in_alone() -> None:
    base_environment = {
        "PATH": "/usr/bin",
        "HOME": "/home/user",
        "XAI_API_KEY": "xai-ambient",
        "GROK_CODE_XAI_API_KEY": "xai-ambient",
        "GROK_AUTH_PATH": "/home/user/.grok/auth.json",
        "GROK_HOME": "/home/user/.grok",
        "GROK_SANDBOX": "strict",
        "CURSOR_API_KEY": "ambient",
        "MNGR_AGENT_STATE_DIR": "/agent/state",
    }

    environment = grok_environment(
        Path("/accounts/x1"), Path("/tmp/grok_home_x"), base_environment
    )

    assert environment == {
        "PATH": "/usr/bin",
        "HOME": "/home/user",
        "GROK_HOME": "/tmp/grok_home_x",
        "GROK_AUTH_PATH": "/accounts/x1/auth.json",
        "GROK_CHANGELOG_OFFLINE": "1",
        "GROK_CODEX_SESSIONS_ENABLED": "0",
        "NO_OPEN_BROWSER": "1",
        **{
            f"GROK_{source}_{cell}_ENABLED": "0"
            for source in ("CLAUDE", "CURSOR")
            for cell in ("SKILLS", "RULES", "AGENTS", "MCPS", "HOOKS", "SESSIONS")
        },
    }


def test_the_home_gets_a_copy_of_the_accounts_config(tmp_path: Path) -> None:
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    (account_dir / "config.toml").write_text('[models]\ndefault = "grok-4.6"\n')
    (account_dir / "auth.json").write_text("{}")
    grok_home = tmp_path / "home"
    grok_home.mkdir()

    seed_grok_home(account_dir, grok_home)

    assert [path.name for path in grok_home.iterdir()] == ["config.toml"]
    assert (grok_home / "config.toml").read_text() == (
        '[models]\ndefault = "grok-4.6"\n'
    )
    assert not (grok_home / "config.toml").is_symlink()


def test_the_home_of_an_account_without_a_config_stays_empty(tmp_path: Path) -> None:
    grok_home = tmp_path / "home"
    grok_home.mkdir()

    seed_grok_home(tmp_path / "account", grok_home)

    assert list(grok_home.iterdir()) == []


def test_parse_returns_the_answer_its_usage_and_the_model_that_ran() -> None:
    outcome = parse_grok_output(_result(result="  Rome trip\n"))

    assert outcome.text == "Rome trip"
    assert outcome.usage == AIUsage(
        input_tokens=5626,
        output_tokens=1245,
        cache_read_tokens=1152,
        cache_write_tokens=0,
    )
    assert outcome.model == "grok-4.7"
    assert outcome.envelope["sessionId"] == _SUCCESS_RESULT["sessionId"]


def test_parse_of_a_result_with_no_spend_reports_no_usage_or_model() -> None:
    stdout = json.dumps(
        {
            key: value
            for key, value in _SUCCESS_RESULT.items()
            if key not in ("usage", "modelUsage")
        }
    )

    outcome = parse_grok_output(stdout)

    assert (outcome.text, outcome.usage, outcome.model) == ("Rome trip", None, None)


def test_parse_names_no_model_for_a_run_on_several() -> None:
    model_usage = {"grok-4.7": {"modelCalls": 1}, "grok-4.6": {"modelCalls": 1}}

    assert parse_grok_output(_result(modelUsage=model_usage)).model is None


@pytest.mark.parametrize(
    "stdout",
    [
        # A turn that ended on a tool call at the turn limit, as grok 2.0.13 printed it.
        _result(stopReason="cancelled", subtype="error", is_error=True, result=""),
        # grok reports a turn cut off at the token limit, or refused, as a success subtype.
        _result(stopReason="max_tokens"),
        _result(stopReason="refusal"),
        # A run grok marks an error, whatever its stop reason.
        _result(subtype="error", is_error=True),
        _result(result=" \n"),
        json.dumps({"stopReason": "end_turn", "type": "result", "is_error": False}),
    ],
    ids=["turn-limit", "max-tokens", "refusal", "error", "blank", "no-result"],
)
def test_parse_raises_for_a_turn_that_did_not_end_on_an_answer(stdout: str) -> None:
    with pytest.raises(ProviderCallError, match="grok gave no answer"):
        parse_grok_output(stdout)


def test_parse_raises_with_the_message_of_an_error_object() -> None:
    stdout = json.dumps({"type": "error", "message": "Couldn't start session: x"})

    with pytest.raises(
        ProviderCallError, match="grok failed: Couldn't start session: x"
    ):
        parse_grok_output(stdout)


@pytest.mark.parametrize("stdout", ["not json", "[]", ""])
def test_parse_raises_when_grok_printed_no_result(stdout: str) -> None:
    with pytest.raises(ProviderCallError, match="grok printed no result"):
        parse_grok_output(stdout)
