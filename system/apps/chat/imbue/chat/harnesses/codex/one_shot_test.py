from pathlib import Path
from typing import Any

import pytest

from imbue.chat.harnesses.codex.account_binding import read_codex_account_base_url
from imbue.chat.harnesses.codex.model import codex_model_options_path
from imbue.chat.harnesses.codex.model import write_codex_model_options
from imbue.chat.harnesses.codex.one_shot import CodexOneShotChoice
from imbue.chat.harnesses.codex.one_shot import CodexOneShotCompletion
from imbue.chat.harnesses.codex.one_shot import choose_codex_one_shot_model
from imbue.chat.harnesses.codex.one_shot import codex_one_shot_argv
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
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


def test_codex_one_shot_argv_reads_the_prompt_from_stdin_and_keeps_nothing() -> None:
    argv = codex_one_shot_argv(CodexOneShotChoice(model="gpt-6-luna", effort="low"), Path("/tmp/answer.txt"), None)

    assert argv[:6] == ["codex", "exec", "--model", "gpt-6-luna", "-c", 'model_reasoning_effort="low"']
    assert {"--ephemeral", "--ignore-user-config", "--skip-git-repo-check"} <= set(argv)
    assert argv[-3:] == ["--output-last-message", "/tmp/answer.txt", "-"]


def test_codex_one_shot_argv_names_the_accounts_endpoint_since_its_config_is_ignored() -> None:
    argv = codex_one_shot_argv(CodexOneShotChoice(), Path("/tmp/answer.txt"), "http://127.0.0.1:4000/v1")

    assert argv[2:4] == ["-c", 'openai_base_url="http://127.0.0.1:4000/v1"']
    assert "--ignore-user-config" in argv


@pytest.mark.parametrize(
    ("config_text", "expected"),
    [
        (
            'cli_auth_credentials_store = "file"\nopenai_base_url = "http://127.0.0.1:4000/v1"\n',
            "http://127.0.0.1:4000/v1",
        ),
        ('cli_auth_credentials_store = "file"\n', None),
        ("openai_base_url = \n", None),
        (None, None),
    ],
)
def test_an_accounts_endpoint_is_the_one_its_codex_config_names(
    tmp_path: Path, config_text: str | None, expected: str | None
) -> None:
    if config_text is not None:
        (tmp_path / "config.toml").write_text(config_text)

    assert read_codex_account_base_url(tmp_path) == expected


def test_codex_one_shot_argv_names_no_model_or_effort_for_the_default() -> None:
    argv = codex_one_shot_argv(CodexOneShotChoice(), Path("/tmp/answer.txt"), None)

    assert "--model" not in argv
    assert "-c" not in argv


# Writes its answer to the file after --output-last-message, as codex exec does.
_ANSWERING_BODY = """cat > /dev/null
while [ $# -gt 0 ]; do
  if [ "$1" = "--output-last-message" ]; then echo "Rome trip: plan five days" > "$2"; fi
  shift
done"""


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
    assert '--model gpt-6-luna -c model_reasoning_effort="low"' in log_path.read_text()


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


def test_complete_raises_when_codex_writes_no_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-sol", is_default=True))
    put_stand_in_cli_on_path(tmp_path, "codex", "cat > /dev/null", monkeypatch)

    with pytest.raises(OneShotCompletionError, match="no answer"):
        _name_a_chat(account_dir)


def test_complete_raises_with_both_models_failures_when_neither_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    put_stand_in_cli_on_path(tmp_path, "codex", 'cat > /dev/null; echo "401 Unauthorized" >&2; exit 1', monkeypatch)

    with pytest.raises(OneShotCompletionError, match="gpt-6-luna: .*401.*default model: .*401"):
        _name_a_chat(account_dir)


def test_complete_gives_up_at_the_callers_timeout_without_asking_the_default_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _account_offering(tmp_path, _model("gpt-6-luna"))
    log_path = put_stand_in_cli_on_path(tmp_path, "codex", "exec sleep 30", monkeypatch)

    with pytest.raises(OneShotCompletionTimeoutError, match="within 1s"):
        CodexOneShotCompletion().complete(
            account_dir,
            "Name this chat.",
            "Plan Rome",
            model_tier=OneShotModelTier.SMALL,
            thinking_token_allowance=None,
            timeout_seconds=1.0,
        )

    assert len(log_path.read_text().splitlines()) == 1
