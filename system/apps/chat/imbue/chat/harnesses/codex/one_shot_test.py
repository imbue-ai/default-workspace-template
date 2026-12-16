from pathlib import Path
from typing import Any

import pytest
from ai_integration.errors import AICallError
from ai_integration.errors import ProviderAuthError
from ai_integration.errors import ProviderTimeoutError

from imbue.chat.harnesses.codex.model import codex_model_options_path
from imbue.chat.harnesses.codex.model import write_codex_model_options
from imbue.chat.harnesses.codex.one_shot import CodexOneShotChoice
from imbue.chat.harnesses.codex.one_shot import CodexOneShotCompletion
from imbue.chat.harnesses.codex.one_shot import choose_codex_one_shot_model
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.testing import put_stand_in_cli_on_path
from imbue.mngr_codex.app_server_client import CodexModel


def _model(slug: str, efforts: tuple[str, ...] = ("low", "medium", "high"), is_default: bool = False) -> CodexModel:
    raw: dict[str, Any] = {
        "id": slug,
        "model": slug,
        "displayName": slug,
        "isDefault": is_default,
        "supportedReasoningEfforts": [{"reasoningEffort": effort} for effort in efforts],
    }
    return CodexModel.model_validate(raw)


def test_the_newest_luna_model_is_chosen_at_its_lowest_effort() -> None:
    models = (
        _model("gpt-6-sol", is_default=True),
        _model("gpt-5.6-luna", efforts=("minimal", "low")),
        _model("gpt-6-luna", efforts=("high", "low", "medium")),
        _model("gpt-6-astra"),
    )

    assert choose_codex_one_shot_model(models, OneShotModelTier.SMALL, None) == CodexOneShotChoice(
        model="gpt-6-luna", effort="low"
    )


def test_the_medium_tier_takes_the_newest_terra_model() -> None:
    models = (
        _model("gpt-6.2-sol", is_default=True),
        _model("gpt-5.6-terra"),
        _model("gpt-6.1-terra", efforts=("low", "medium", "high")),
        _model("gpt-6-luna"),
    )

    assert choose_codex_one_shot_model(models, OneShotModelTier.MEDIUM, None) == CodexOneShotChoice(
        model="gpt-6.1-terra", effort="low"
    )


def test_a_call_allowed_to_think_runs_at_medium_effort_where_the_model_offers_it() -> None:
    models = (_model("gpt-6.1-terra", efforts=("low", "medium", "high")),)

    assert choose_codex_one_shot_model(models, OneShotModelTier.MEDIUM, 4000) == CodexOneShotChoice(
        model="gpt-6.1-terra", effort="medium"
    )


def test_a_call_allowed_to_think_keeps_the_lowest_effort_of_a_model_with_no_medium_one() -> None:
    models = (_model("gpt-6.1-terra", efforts=("high", "minimal")),)

    assert choose_codex_one_shot_model(models, OneShotModelTier.MEDIUM, 4000) == CodexOneShotChoice(
        model="gpt-6.1-terra", effort="minimal"
    )


def test_an_account_with_no_terra_model_runs_the_medium_tier_on_its_default_model() -> None:
    models = (_model("gpt-6-luna"), _model("gpt-6.2-sol", is_default=True))

    assert choose_codex_one_shot_model(models, OneShotModelTier.MEDIUM, 4000) == CodexOneShotChoice(
        model=None, effort="medium"
    )


def test_an_account_with_no_luna_model_keeps_its_default_model_at_that_models_lowest_effort() -> None:
    models = (_model("gpt-6-astra"), _model("gpt-6-sol", efforts=("medium", "high"), is_default=True))

    assert choose_codex_one_shot_model(models, OneShotModelTier.SMALL, None) == CodexOneShotChoice(
        model=None, effort="medium"
    )


def test_an_account_whose_models_are_unknown_runs_entirely_on_its_defaults() -> None:
    assert choose_codex_one_shot_model((), OneShotModelTier.SMALL, None) == CodexOneShotChoice()


# What codex exec --json prints for one answer; the answer drops the space around the message.
_ANSWER_EVENTS = (
    """printf '%s\\n' '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","""
    """"text":"  Rome trip: plan five days\\n"}}'\n"""
    """printf '%s\\n' '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}'"""
)
_EMPTY_ANSWER_EVENTS = (
    """printf '%s\\n' '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":""}}'\n"""
    """printf '%s\\n' '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}'"""
)
_ANSWERING_BODY = "cat > /dev/null\n" + _ANSWER_EVENTS


def _account_offering(tmp_path: Path, *models: CodexModel) -> Path:
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    write_codex_model_options(codex_model_options_path(account_dir), models)
    return account_dir


def _name_a_chat(account_dir: Path) -> str:
    """The call chat naming makes: the small tier, with no thinking."""
    return CodexOneShotCompletion().complete(
        account_dir,
        "Name this chat.",
        "Plan Rome",
        model_tier=OneShotModelTier.SMALL,
        thinking_token_allowance=None,
        timeout_seconds=60.0,
    )


def test_complete_answers_on_the_luna_model_the_account_offers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-sol", is_default=True), _model("gpt-6-luna"))
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", _ANSWERING_BODY, monkeypatch)

    answer = _name_a_chat(account_dir)

    assert answer == "Rome trip: plan five days"
    assert log_path.read_text() == (
        'exec --model gpt-6-luna -c model_reasoning_effort="low" --ignore-user-config --ignore-rules --ephemeral '
        "--skip-git-repo-check --sandbox read-only --color never --json -\n"
    )


def test_complete_leads_the_prompt_with_the_instructions_on_the_accounts_own_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-server-5813")
    monkeypatch.setenv("CODEX_API_KEY", "sk-server-codex-5813")
    monkeypatch.setenv("CODEX_HOME", "/somewhere/else")
    env_path = tmp_path / "env.txt"
    body = f'cat > "{tmp_path}/stdin.txt"\nenv > "{env_path}"\n' + _ANSWER_EVENTS
    put_stand_in_cli_on_path(tmp_path, "codex", body, monkeypatch)

    _name_a_chat(account_dir)

    assert (tmp_path / "stdin.txt").read_text() == "Name this chat.\n\nPlan Rome"
    env = dict(line.split("=", 1) for line in env_path.read_text().splitlines() if "=" in line)
    assert env["CODEX_HOME"] == str(account_dir)
    assert {"OPENAI_API_KEY", "CODEX_API_KEY"} & set(env) == set()


def test_complete_sends_codex_to_the_endpoint_the_accounts_config_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    (account_dir / "config.toml").write_text(
        'cli_auth_credentials_store = "file"\nopenai_base_url = "http://127.0.0.1:4000/v1"\n'
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", _ANSWERING_BODY, monkeypatch)

    answer = _name_a_chat(account_dir)

    assert answer == "Rome trip: plan five days"
    assert log_path.read_text() == (
        'exec --model gpt-6-luna -c model_reasoning_effort="low" -c openai_base_url="http://127.0.0.1:4000/v1" '
        "--ignore-user-config --ignore-rules --ephemeral --skip-git-repo-check --sandbox read-only --color never "
        "--json -\n"
    )


def test_complete_logs_an_accounts_config_that_cannot_be_read_and_answers_without_an_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loguru_records: list[str]
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    (account_dir / "config.toml").write_text("openai_base_url = \n")
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", _ANSWERING_BODY, monkeypatch)

    answer = _name_a_chat(account_dir)

    assert answer == "Rome trip: plan five days"
    assert "openai_base_url" not in log_path.read_text()
    assert any(
        record.startswith(f"WARNING Calling the codex account at {account_dir} without an endpoint")
        and "cannot be read" in record
        for record in loguru_records
    )


def test_complete_falls_back_to_the_default_model_when_the_chosen_one_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    body = 'case " $* " in *" --model "*) echo "model is not supported" >&2; exit 1;; esac\n' + _ANSWERING_BODY
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", body, monkeypatch)

    answer = _name_a_chat(account_dir)

    assert answer == "Rome trip: plan five days"
    calls = log_path.read_text().splitlines()
    assert len(calls) == 2
    assert "--model gpt-6-luna" in calls[0]
    assert "--model" not in calls[1]


def test_complete_falls_back_to_the_default_model_when_the_chosen_one_gives_no_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    body = (
        "cat > /dev/null\n"
        'case " $* " in *" --model "*)\n' + _EMPTY_ANSWER_EVENTS + "\nexit 0;;\nesac\n" + _ANSWER_EVENTS
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", body, monkeypatch)

    answer = _name_a_chat(account_dir)

    assert answer == "Rome trip: plan five days"
    calls = log_path.read_text().splitlines()
    assert ["--model gpt-6-luna" in calls[0], "--model" in calls[1]] == [True, False]


def test_complete_raises_when_codex_answers_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-sol", is_default=True))
    put_stand_in_cli_on_path(tmp_path, "codex", "cat > /dev/null\n" + _EMPTY_ANSWER_EVENTS, monkeypatch)

    with pytest.raises(AICallError, match="no answer"):
        _name_a_chat(account_dir)


def test_complete_raises_with_both_models_failures_when_neither_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    put_stand_in_cli_on_path(
        tmp_path, "codex", 'cat > /dev/null; echo "500 Internal Server Error" >&2; exit 1', monkeypatch
    )

    with pytest.raises(AICallError, match="gpt-6-luna: .*500.*default model: .*500"):
        _name_a_chat(account_dir)


def test_a_refused_sign_in_is_raised_without_asking_the_default_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    log_path = put_stand_in_cli_on_path(
        tmp_path, "codex", 'cat > /dev/null; echo "401 Unauthorized" >&2; exit 1', monkeypatch
    )

    with pytest.raises(ProviderAuthError, match="401 Unauthorized"):
        _name_a_chat(account_dir)

    assert len(log_path.read_text().splitlines()) == 1


def test_complete_gives_up_at_the_callers_timeout_without_asking_the_default_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", "exec sleep 30", monkeypatch)

    with pytest.raises(ProviderTimeoutError, match="within 1s"):
        CodexOneShotCompletion().complete(
            account_dir,
            "Name this chat.",
            "Plan Rome",
            model_tier=OneShotModelTier.SMALL,
            thinking_token_allowance=None,
            timeout_seconds=1.0,
        )

    assert len(log_path.read_text().splitlines()) == 1
