"""grok's one-shot completion: ``grok -p`` with no tools on the account's credential and default model."""

from collections.abc import Sequence
from pathlib import Path

from ai_integration.harnesses.grok.runner import GrokRunner

from imbue.chat.harnesses.one_shot import HarnessOneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCandidate
from imbue.chat.harnesses.one_shot import OneShotModelTier


class GrokOneShotCompletion(HarnessOneShotCompletion):
    """Every tier runs on the account's default model, at that model's own reasoning effort."""

    def candidates(
        self, account_dir: Path, model_tier: OneShotModelTier, thinking_token_allowance: int | None
    ) -> Sequence[OneShotCandidate]:
        return (OneShotCandidate(runner=GrokRunner(), model=None),)
