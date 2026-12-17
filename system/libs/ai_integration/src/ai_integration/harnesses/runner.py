"""What every harness's runner answers: one run of its CLI on one account.

A runner is built with what is particular to its harness (codex's endpoint, pi's provider, the API key a claude or agy
task runs on) and runs completions and tasks every harness takes the same way. ``ai_integration.account_calls`` builds
one from an account's credential and picks the model and the effort level a run asks for; a runner whose CLI's
default does not suit a completion sends a level of its own when none is asked. Every runner raises the library's
errors: ``ProviderTimeoutError`` for a run that did not finish in time, ``ModelRequiredError`` for one that
names no model where its CLI has no default, and a ``ProviderCallError`` naming why for one that failed.
"""

from abc import ABC, abstractmethod
from pathlib import Path

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from ai_integration.data_types import AIEffort, AIUsage


class HarnessCompletion(FrozenModel):
    """One prompt answered with no tools, from a directory with no project in it."""

    prompt: str = Field(description="The prompt")
    system: str = Field(description="The system prompt, which frames the task")
    account_dir: Path = Field(description="The account folder the CLI runs on")
    model: str | None = Field(description="The model; None for the account's default")
    effort: AIEffort | None = Field(
        description="The effort level to send, one the CLI takes; None for the runner's default, the CLI's unless the runner names its own"
    )
    timeout_seconds: float = Field(description="How long the CLI may take")


class HarnessTask(FrozenModel):
    """One agentic task, with the CLI's tools, run in a directory."""

    prompt: str = Field(description="The task")
    instructions: str | None = Field(
        description="Instructions layered on the CLI's own agent; None for none"
    )
    account_dir: Path = Field(description="The account folder the CLI runs on")
    model: str | None = Field(description="The model; None for the account's default")
    effort: AIEffort | None = Field(
        description="The effort level to send, one the CLI takes; None for its default"
    )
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
    model: str | None = Field(
        description="The one model the CLI reports the run used; None when it reports none"
    )
    effort: AIEffort | None = Field(
        description="The effort level the run sent; None when it sent none"
    )
    raw: dict[str, object] = Field(description="What the CLI printed, decoded")


class HarnessRunner(ABC):
    """Runs one harness's CLI for a completion or a task."""

    @abstractmethod
    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        """The CLI's answer to ``completion``."""

    @abstractmethod
    def run_task(self, task: HarnessTask) -> HarnessAnswer:
        """The CLI's answer once it has done ``task``."""
