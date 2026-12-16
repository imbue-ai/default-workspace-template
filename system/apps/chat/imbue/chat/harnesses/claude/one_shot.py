"""Claude's one-shot completion: ``claude -p`` on the model of the asked size the account answers on, under its
config dir."""

from collections.abc import Mapping
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from ai_integration.harnesses.claude.runner import ClaudeRunner

from imbue.chat.harnesses.one_shot import HarnessOneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCandidate
from imbue.chat.harnesses.one_shot import OneShotModelTier

# For each tier, the alias the pinned Claude Code resolves rather than a dated id, so it follows the CLI's own
# idea of the current model of that size; then None, the account's default model, for an account that refuses it.
ONE_SHOT_MODEL_PREFERENCE_BY_TIER: Final[Mapping[OneShotModelTier, tuple[str | None, ...]]] = {
    OneShotModelTier.SMALL: ("haiku", None),
    OneShotModelTier.MEDIUM: ("sonnet", None),
}


class ClaudeOneShotCompletion(HarnessOneShotCompletion):
    """Runs ``claude -p`` from an empty directory, so no project instructions or hooks reach the answer."""

    def candidates(
        self, account_dir: Path, model_tier: OneShotModelTier, thinking_token_allowance: int | None
    ) -> Sequence[OneShotCandidate]:
        # An account that thinks by default spends most of a short answer's time thinking: measured
        # on Haiku, about 3s with thinking against under 1s without, for the same name. So thinking is
        # off unless the caller allows some. A model that decides for itself how much to think is asked
        # the same way whatever this says.
        runner = ClaudeRunner(max_thinking_tokens=0 if thinking_token_allowance is None else thinking_token_allowance)
        return tuple(
            OneShotCandidate(runner=runner, model=model) for model in ONE_SHOT_MODEL_PREFERENCE_BY_TIER[model_tier]
        )
