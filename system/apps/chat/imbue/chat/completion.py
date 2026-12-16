"""The call the chat asks a model one question with, outside any chat's transcript."""

from typing import Protocol
from typing import runtime_checkable

from ai_integration.data_types import AIEffort
from ai_integration.data_types import AIResult


@runtime_checkable
class Completion(Protocol):
    """``ai_integration.ai.complete`` as the chat calls it: one answer on the named account, paid for by it."""

    def __call__(
        self,
        prompt: str,
        *,
        system: str,
        model: str | None = None,
        account: str | None = None,
        timeout_seconds: float = ...,
        effort: AIEffort | str | None = None,
    ) -> AIResult: ...
