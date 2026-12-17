from collections.abc import Callable

from ai_integration.ai import DEFAULT_COMPLETION_TIMEOUT_SECONDS
from ai_integration.data_types import AIBilling
from ai_integration.data_types import AIEffort
from ai_integration.data_types import AIProvider
from ai_integration.data_types import AIResult
from ai_integration.errors import AICallError


class ScriptedCompletion:
    """Answers each call with the next scripted answer (an error is raised instead), recording what was asked."""

    def __init__(self, answers: list[str | AICallError]) -> None:
        self.answers = answers
        self.prompts: list[str] = []
        self.system_prompts: list[str] = []
        self.models: list[str | None] = []
        self.accounts: list[str | None] = []
        self.efforts: list[AIEffort | str | None] = []
        self.timeouts_seconds: list[float] = []
        # Runs during each call, for what happens elsewhere while the model is answering.
        self.on_call: Callable[[], None] | None = None

    def __call__(
        self,
        prompt: str,
        *,
        system: str,
        model: str | None = None,
        account: str | None = None,
        timeout_seconds: float = DEFAULT_COMPLETION_TIMEOUT_SECONDS,
        effort: AIEffort | str | None = None,
    ) -> AIResult:
        self.prompts.append(prompt)
        self.system_prompts.append(system)
        self.models.append(model)
        self.accounts.append(account)
        self.efforts.append(effort)
        self.timeouts_seconds.append(timeout_seconds)
        if self.on_call is not None:
            self.on_call()
        answer = self.answers.pop(0)
        if isinstance(answer, AICallError):
            raise answer
        return AIResult(
            text=answer,
            provider=AIProvider.ANTHROPIC,
            account_id=account or "default",
            model=model,
            usage=None,
            billing=AIBilling.SUBSCRIPTION,
            cost_usd=None,
            raw={},
        )
