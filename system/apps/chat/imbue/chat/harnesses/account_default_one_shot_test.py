import json
from pathlib import Path
from typing import Final

import pytest
from ai_integration.data_types import AIUsage
from ai_integration.grok_exec import grok_environment
from ai_integration.litellm_call import LiteLLMReply
from ai_integration.litellm_call import LiteLLMRequest
from ai_integration.testing import write_agy_gemini_api_key
from ai_integration.testing import write_agy_sign_in
from ai_integration.testing import write_ai_accounts
from ai_integration.testing import write_grok_sign_in
from ai_integration.testing import write_pi_key

from imbue.chat.harnesses.account_default_one_shot import AccountDefaultOneShotCompletion
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.harnesses.registry import build_one_shot_completion
from imbue.chat.testing import put_stand_in_cli_on_path
from imbue.mngr_grok.grok_config import build_pinned_grok_environment

# What grok 2.0.15 prints for a `grok -p --output-format json` run that answered, cut to the fields read.
_GROK_ANSWER: Final = json.dumps(
    {"stopReason": "end_turn", "type": "result", "is_error": False, "result": "Rome trip", "modelUsage": {"m": {}}}
)


# What agy --output-format json prints for a turn that answered, cut to the fields read.
_AGY_ANSWER: Final = json.dumps({"status": "SUCCESS", "response": "Rome trip", "usage": {"input_tokens": 3}})
# The event pi --mode json prints for an assistant message that answered, cut to the fields read.
_PI_ANSWER: Final = json.dumps(
    {
        "type": "message_end",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "Rome trip"}], "stopReason": "stop"},
    }
)


def _grok_body(tmp_path: Path, then: str) -> str:
    """A grok stand-in that records its home, sign-in and prompt in ``tmp_path``, writes in its home, then runs ``then``."""
    return (
        f'{{ echo "home=$GROK_HOME"; echo "auth=$GROK_AUTH_PATH"; echo "key=${{XAI_API_KEY-unset}}"; '
        f'echo "home_files=$(ls -A "$GROK_HOME")"; }} > "{tmp_path}/grok-run.txt"\n'
        f'cat > "{tmp_path}/grok-stdin.txt"\n'
        'mkdir "$GROK_HOME/sessions"\n' + then
    )


def _grok_run(tmp_path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in (tmp_path / "grok-run.txt").read_text().splitlines())


def _grok_account(tmp_path: Path) -> Path:
    root = write_ai_accounts(tmp_path / "accounts", [("x1", "grok", "Grok")])
    write_grok_sign_in(root / "x1")
    return root / "x1"


def _registered(harness: HarnessType) -> OneShotCompletion:
    completion = build_one_shot_completion(harness)
    assert completion is not None
    return completion


def _name_a_chat(completion: OneShotCompletion, account_dir: Path, timeout_seconds: float = 30.0) -> str:
    """The call chat naming makes: the small tier, with no thinking."""
    return completion.complete(
        account_dir,
        "Name this chat.",
        "Plan Rome",
        model_tier=OneShotModelTier.SMALL,
        thinking_token_allowance=None,
        timeout_seconds=timeout_seconds,
    )


def _contents_under(directory: Path) -> dict[Path, bytes]:
    return {path.relative_to(directory): path.read_bytes() for path in directory.rglob("*") if path.is_file()}


@pytest.mark.parametrize("model_tier", list(OneShotModelTier))
def test_a_grok_chat_is_answered_by_grok_on_its_account_and_default_model(
    model_tier: OneShotModelTier, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _grok_account(tmp_path)
    account_contents = _contents_under(account_dir)
    log_path = put_stand_in_cli_on_path(tmp_path, "grok", _grok_body(tmp_path, f"echo '{_GROK_ANSWER}'"), monkeypatch)
    monkeypatch.setenv("XAI_API_KEY", "the-servers-own")

    answer = _registered(HarnessType.GROK).complete(
        account_dir,
        "Name this chat.",
        "Plan Rome",
        model_tier=model_tier,
        thinking_token_allowance=4000,
        timeout_seconds=30.0,
    )

    assert answer == "Rome trip"
    run = _grok_run(tmp_path)
    assert run["auth"] == str(account_dir / "auth.json")
    assert run["key"] == "unset"
    assert run["home_files"] == "config.toml"
    assert (tmp_path / "grok-stdin.txt").read_text() == "Name this chat.\n\nPlan Rome"
    (argv,) = log_path.read_text().splitlines()
    assert "--max-turns 1" in argv
    assert "--model" not in argv
    assert not Path(run["home"]).exists()
    assert _contents_under(account_dir) == account_contents


@pytest.mark.parametrize(
    ("then", "message"),
    [
        pytest.param(
            """echo '{"type": "error", "message": "not signed in"}'; exit 1""",
            "exited 1: not signed in",
            id="error",
        ),
        pytest.param(
            """echo '{"stopReason": "max_tokens", "type": "result", "is_error": false, "result": "Rome"}'""",
            "no answer",
            id="cut-off",
        ),
    ],
)
def test_a_grok_call_that_gives_no_answer_raises_with_grok_s_reason(
    then: str, message: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _grok_account(tmp_path)
    put_stand_in_cli_on_path(tmp_path, "grok", _grok_body(tmp_path, then), monkeypatch)

    with pytest.raises(OneShotCompletionError, match=message):
        _name_a_chat(AccountDefaultOneShotCompletion(), account_dir)


def test_a_grok_call_gives_up_at_the_callers_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account_dir = _grok_account(tmp_path)
    put_stand_in_cli_on_path(tmp_path, "grok", _grok_body(tmp_path, "exec sleep 30"), monkeypatch)

    with pytest.raises(OneShotCompletionTimeoutError, match="within 1s"):
        _name_a_chat(AccountDefaultOneShotCompletion(), account_dir, timeout_seconds=1.0)

    assert not Path(_grok_run(tmp_path)["home"]).exists()


def test_a_grok_one_shot_runs_on_every_pin_mngr_sets_on_an_isolated_grok(tmp_path: Path) -> None:
    grok_home = tmp_path / "home"

    environment = grok_environment(tmp_path / "x1", grok_home, {})

    pins = build_pinned_grok_environment(grok_home=grok_home, is_isolated_from_claude_config=True)
    assert pins.items() <= environment.items()


def test_an_account_folder_the_index_does_not_list_raises_before_running_a_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_dir = _grok_account(tmp_path)
    log_path = put_stand_in_cli_on_path(tmp_path, "grok", _grok_body(tmp_path, ""), monkeypatch)
    stray_dir = account_dir.parent / "x9"
    stray_dir.mkdir()

    with pytest.raises(OneShotCompletionError, match="No signed-in account has the id 'x9'"):
        _name_a_chat(AccountDefaultOneShotCompletion(), stray_dir)

    assert not log_path.exists()


def test_a_signed_out_grok_account_raises_before_running_grok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account_dir = _grok_account(tmp_path)
    (account_dir / "auth.json").unlink()
    log_path = put_stand_in_cli_on_path(tmp_path, "grok", _grok_body(tmp_path, ""), monkeypatch)

    with pytest.raises(OneShotCompletionError, match="signed out"):
        _name_a_chat(AccountDefaultOneShotCompletion(), account_dir)

    assert not log_path.exists()


def test_an_antigravity_chat_on_a_google_sign_in_is_answered_by_agy_on_that_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("g1", "google", "Gemini")])
    token = write_agy_sign_in(root / "g1")
    body = (
        f'readlink "$HOME/.gemini/antigravity-cli/antigravity-oauth-token" > "{tmp_path}/agy-token-link.txt"\n'
        f'cat > "{tmp_path}/agy-stdin.txt"\n'
        f"echo '{_AGY_ANSWER}'"
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "agy", body, monkeypatch)

    answer = _name_a_chat(_registered(HarnessType.ANTIGRAVITY), root / "g1")

    assert answer == "Rome trip"
    assert (tmp_path / "agy-token-link.txt").read_text().strip() == str(token)
    assert (tmp_path / "agy-stdin.txt").read_text() == "Name this chat.\n\nPlan Rome"
    (argv,) = log_path.read_text().splitlines()
    assert "--dangerously-skip-permissions" not in argv
    assert "--model" not in argv


def test_an_antigravity_chat_on_a_gemini_key_is_answered_by_the_gemini_api_on_that_key(tmp_path: Path) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("g1", "google", "Gemini")])
    write_agy_gemini_api_key(root / "g1", "AIza-account-key-7310")
    requests: list[LiteLLMRequest] = []

    def answer_with(request: LiteLLMRequest) -> LiteLLMReply:
        requests.append(request)
        return LiteLLMReply(text="Rome trip", usage=AIUsage(input_tokens=3, output_tokens=2), cost_usd=None, raw={})

    answer = _name_a_chat(AccountDefaultOneShotCompletion(litellm_caller=answer_with), root / "g1")

    assert answer == "Rome trip"
    (request,) = requests
    assert (request.system, request.prompt) == ("Name this chat.", "Plan Rome")
    assert request.api_key.get_secret_value() == "AIza-account-key-7310"
    assert request.model.startswith("gemini/")


def test_a_pi_chat_is_answered_by_pi_on_its_accounts_key_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("k1", "api-key", "Groq")])
    write_pi_key(root / "k1", "groq")
    body = (
        f'echo "$PI_CODING_AGENT_DIR" > "{tmp_path}/pi-agent-dir.txt"\n'
        f'cat > "{tmp_path}/pi-stdin.txt"\n'
        f"echo '{_PI_ANSWER}'"
    )
    log_path = put_stand_in_cli_on_path(tmp_path, "pi", body, monkeypatch)

    answer = _name_a_chat(_registered(HarnessType.PI_CODING), root / "k1")

    assert answer == "Rome trip"
    assert (tmp_path / "pi-agent-dir.txt").read_text().strip() == str(root / "k1")
    assert (tmp_path / "pi-stdin.txt").read_text() == "Plan Rome"
    (argv,) = log_path.read_text().splitlines()
    assert " --no-tools " in f" {argv} "
    assert " --provider groq " in f" {argv} "


def test_a_pi_call_that_fails_raises_with_pi_s_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("k1", "api-key", "Groq")])
    write_pi_key(root / "k1", "groq")
    put_stand_in_cli_on_path(
        tmp_path, "pi", "cat > /dev/null; echo 'No API key found for groq.' >&2; exit 1", monkeypatch
    )

    with pytest.raises(OneShotCompletionError, match="pi exited 1: No API key found for groq."):
        _name_a_chat(_registered(HarnessType.PI_CODING), root / "k1")
