from pathlib import Path

import pytest
from ai_integration.errors import AICallError

from imbue.chat.harnesses.mock_one_shot_test import FixedCandidatesOneShotCompletion
from imbue.chat.harnesses.mock_one_shot_test import ScriptedHarnessRunner
from imbue.chat.harnesses.one_shot import OneShotCandidate
from imbue.chat.harnesses.one_shot import OneShotModelTier

_NO_SCRATCH_SPACE = OSError(28, "No space left on device")


def _ask(completion: FixedCandidatesOneShotCompletion, tmp_path: Path) -> str:
    return completion.complete(
        tmp_path / "account",
        "Name this chat.",
        "Plan Rome",
        model_tier=OneShotModelTier.SMALL,
        thinking_token_allowance=None,
        timeout_seconds=60.0,
    )


def test_a_runner_that_cannot_set_up_moves_on_to_the_next_candidate(tmp_path: Path) -> None:
    completion = FixedCandidatesOneShotCompletion(
        (
            OneShotCandidate(runner=ScriptedHarnessRunner(_NO_SCRATCH_SPACE), model="small-model"),
            OneShotCandidate(runner=ScriptedHarnessRunner(" Rome trip\n"), model=None),
        )
    )

    assert _ask(completion, tmp_path) == "Rome trip"


def test_a_runner_that_cannot_set_up_fails_the_call_as_an_ai_call_error(tmp_path: Path) -> None:
    """The chat's callers catch only AICallError, so an OSError a runner raises reaches them as one."""
    completion = FixedCandidatesOneShotCompletion(
        (OneShotCandidate(runner=ScriptedHarnessRunner(_NO_SCRATCH_SPACE), model="small-model"),)
    )

    with pytest.raises(AICallError, match="small-model: .*No space left on device"):
        _ask(completion, tmp_path)
