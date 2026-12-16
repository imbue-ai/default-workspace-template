from collections.abc import Callable
from collections.abc import Sequence
from pathlib import Path

from ai_integration.errors import AICallError
from ai_integration.harnesses.runner import HarnessAnswer
from ai_integration.harnesses.runner import HarnessCompletion
from ai_integration.harnesses.runner import HarnessRunner

from imbue.chat.harnesses.one_shot import HarnessOneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCandidate
from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotModelTier


class ScriptedOneShotCompletion(OneShotCompletion):
    """Answers each call with the next scripted answer (an exception is raised instead), recording what was asked."""

    def __init__(self, answers: list[str | AICallError]) -> None:
        self.answers = answers
        self.prompts: list[str] = []
        self.system_prompts: list[str] = []
        self.model_tiers: list[OneShotModelTier] = []
        self.thinking_token_allowances: list[int | None] = []
        self.timeouts_seconds: list[float] = []
        # Runs during each call, for what happens elsewhere while the model is answering.
        self.on_call: Callable[[], None] | None = None

    def complete(
        self,
        account_dir: Path,
        system_prompt: str,
        prompt: str,
        *,
        model_tier: OneShotModelTier,
        thinking_token_allowance: int | None,
        timeout_seconds: float,
    ) -> str:
        self.prompts.append(prompt)
        self.system_prompts.append(system_prompt)
        self.model_tiers.append(model_tier)
        self.thinking_token_allowances.append(thinking_token_allowance)
        self.timeouts_seconds.append(timeout_seconds)
        if self.on_call is not None:
            self.on_call()
        answer = self.answers.pop(0)
        if isinstance(answer, AICallError):
            raise answer
        return answer


class ScriptedHarnessRunner(HarnessRunner):
    """A runner that answers every completion with ``answer``, or raises it when it is an exception."""

    def __init__(self, answer: str | Exception) -> None:
        self.answer = answer

    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        if isinstance(self.answer, Exception):
            raise self.answer
        return HarnessAnswer(text=self.answer, usage=None, cost_usd=None, raw={})


class FixedCandidatesOneShotCompletion(HarnessOneShotCompletion):
    """Asks the same candidates whatever the account, tier or thinking allowance."""

    def __init__(self, candidates: Sequence[OneShotCandidate]) -> None:
        self.fixed_candidates = tuple(candidates)

    def candidates(
        self, account_dir: Path, model_tier: OneShotModelTier, thinking_token_allowance: int | None
    ) -> Sequence[OneShotCandidate]:
        return self.fixed_candidates
