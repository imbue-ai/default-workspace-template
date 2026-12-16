"""What every harness's runner answers: one call of its CLI on one account.

A runner is built with what is particular to its harness (claude's thinking allowance,
codex's reasoning effort and endpoint, pi's provider, agy's Gemini key) and then runs calls
that every harness takes the same way. ``ai_integration.account_calls`` builds one from an
account's credential; the chat app builds one for each model it asks a one-shot question of.
Every runner raises the library's errors: ``ProviderTimeoutError`` for a call that did not
finish in time, ``ModelRequiredError`` for one that names no model where its CLI has no
default, and a ``ProviderCallError`` naming why for one that failed.
"""

from abc import ABC, abstractmethod
from pathlib import Path

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from ai_integration.data_types import AIUsage


class HarnessCompletion(FrozenModel):
    """One prompt answered with no tools, from a directory with no project in it."""

    prompt: str = Field(description="The prompt")
    system: str = Field(description="The system prompt, which frames the task")
    account_dir: Path = Field(description="The account folder the CLI runs on")
    model: str | None = Field(description="The model; None for the account's default")
    timeout_seconds: float = Field(description="How long the CLI may take")


class HarnessTask(FrozenModel):
    """One agentic task, with the CLI's tools, run in a directory."""

    prompt: str = Field(description="The task")
    instructions: str | None = Field(
        description="Instructions layered on the CLI's own agent; None for none"
    )
    account_dir: Path = Field(description="The account folder the CLI runs on")
    model: str | None = Field(description="The model; None for the account's default")
    working_dir: Path = Field(description="The directory the task runs in")
    timeout_seconds: float = Field(description="How long the CLI may take")


class HarnessAnswer(FrozenModel):
    """What one run of a harness's CLI answered."""

    text: str = Field(description="The answer")
    usage: AIUsage | None = Field(
        description="Token counts, or None when the CLI reports none; input_tokens excludes cache reads and writes"
    )
    cost_usd: float | None = Field(
        description="Dollars the CLI priced the run at; None when it prices none"
    )
    raw: dict[str, object] = Field(description="What the CLI printed, decoded")


class HarnessRunner(ABC):
    """Runs one harness's CLI for a completion."""

    @abstractmethod
    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        """The CLI's answer to ``completion``."""


class HarnessTaskRunner(HarnessRunner):
    """A runner whose CLI can also be given a task, with its tools."""

    @abstractmethod
    def run_task(self, task: HarnessTask) -> HarnessAnswer:
        """The CLI's answer once it has done ``task``."""
