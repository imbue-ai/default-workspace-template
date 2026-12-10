"""Unit tests for asking a grok account for its models: `grok models` run on the account folder."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.harnesses.grok.account_models import GrokAccountProbeError
from imbue.chat.harnesses.grok.account_models import refresh_grok_account_models
from imbue.concurrency_group.errors import ProcessError


class _Finished:
    def __init__(self, returncode: int = 0, stderr: str = "", is_timed_out: bool = False) -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.is_timed_out = is_timed_out


def _runner_returning(finished: _Finished, seen: dict[str, Any] | None = None) -> Callable[..., _Finished]:
    def run(**kwargs: Any) -> _Finished:
        if seen is not None:
            seen.update(kwargs)
        return finished

    return run


def _runner_that_cannot_start(**kwargs: Any) -> _Finished:
    raise ProcessError(command=tuple(kwargs["command"]), stdout="", stderr="grok: not found")


def test_grok_models_runs_with_the_account_folder_as_its_home_and_its_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XAI_API_KEY", "xai-ambient")
    monkeypatch.setenv("GROK_AUTH_PATH", "/elsewhere/auth.json")
    seen: dict[str, Any] = {}

    refresh_grok_account_models(tmp_path, _runner_returning(_Finished(), seen))

    assert seen["command"] == ["grok", "models"]
    assert seen["env"]["GROK_HOME"] == str(tmp_path)
    assert seen["env"]["GROK_AUTH_PATH"] == str(tmp_path / "auth.json")
    assert "XAI_API_KEY" not in seen["env"]


@pytest.mark.parametrize(
    ("runner", "reason"),
    [
        pytest.param(_runner_that_cannot_start, "could not run", id="grok_missing"),
        pytest.param(_runner_returning(_Finished(is_timed_out=True)), "did not finish", id="timed_out"),
        pytest.param(_runner_returning(_Finished(returncode=2, stderr="boom")), "exited 2: boom", id="failed"),
    ],
)
def test_a_grok_models_that_does_not_finish_cleanly_is_an_error(
    tmp_path: Path, runner: Callable[..., _Finished], reason: str
) -> None:
    with pytest.raises(GrokAccountProbeError, match=reason):
        refresh_grok_account_models(tmp_path, runner)
