import json
from pathlib import Path
from typing import Final

import pytest
from ai_integration.testing import write_ai_accounts
from ai_integration.testing import write_grok_sign_in

from imbue.chat.harnesses.account_default_one_shot import AccountDefaultOneShotCompletion
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.harnesses.registry import build_one_shot_completion
from imbue.chat.testing import put_stand_in_cli_on_path

# What grok 2.0.15 prints for a `grok -p --output-format json` run that answered, cut to the fields read.
_GROK_ANSWER: Final = json.dumps(
    {"stopReason": "end_turn", "type": "result", "is_error": False, "result": "Rome trip", "modelUsage": {"m": {}}}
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
