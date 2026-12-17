import json
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_integration.data_types import AIEffort, AIUsage
from ai_integration.errors import (
    ModelRequiredError,
    ProviderCallError,
    ProviderTimeoutError,
)
from ai_integration.failures import provider_call_error
from ai_integration.harnesses.pi_coding.failures import classify_pi_failure
from ai_integration.harnesses.process import run_in_own_process_group
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessRunner,
    HarnessTask,
)

PI_AGENT_DIR_ENV_VAR: Final = "PI_CODING_AGENT_DIR"

_STDERR_DETAIL_CHARS: Final = 500
_LINE_DETAIL_CHARS: Final = 200
_SYSTEM_PROMPT_FILENAME: Final = "system-prompt.txt"
_INSTRUCTIONS_FILENAME: Final = "instructions.txt"
_MESSAGE_END_EVENT: Final = "message_end"
_ASSISTANT_ROLE: Final = "assistant"
_TEXT_BLOCK: Final = "text"
_FAILED_STOP_REASONS: Final = frozenset({"error", "aborted"})

# The variables pi 0.87.1 and its bundled SDKs read for a call's key, endpoint, headers or billing account
_CREDENTIAL_ENVIRONMENT_PREFIXES: Final = ("AWS_",)
_CREDENTIAL_ENVIRONMENT_VARIABLES: Final = frozenset(
    {
        "AI_GATEWAY_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_CUSTOM_HEADERS",
        "ANTHROPIC_OAUTH_TOKEN",
        "ANT_LING_API_KEY",
        "AZURE_OPENAI_API_KEY",
        "BASETEN_API_KEY",
        "CEREBRAS_API_KEY",
        "CLOUDFLARE_API_KEY",
        "COPILOT_GITHUB_TOKEN",
        "DEEPSEEK_API_KEY",
        "FIREWORKS_API_KEY",
        "GCLOUD_PROJECT",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_API_KEY",
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_GEMINI_BASE_URL",
        "GOOGLE_GENAI_API_KEY",
        "GOOGLE_GENAI_USE_ENTERPRISE",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_VERTEX_BASE_URL",
        "GROQ_API_KEY",
        "HF_TOKEN",
        "KIMI_API_KEY",
        "META_API_KEY",
        "MINIMAX_API_KEY",
        "MINIMAX_CN_API_KEY",
        "MISTRAL_API_KEY",
        "MOONSHOT_API_KEY",
        "NVIDIA_API_KEY",
        "OPENAI_ADMIN_KEY",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_CUSTOM_HEADERS",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
        "OPENCODE_API_KEY",
        "OPENROUTER_API_KEY",
        "QWEN_TOKEN_PLAN_API_KEY",
        "QWEN_TOKEN_PLAN_CN_API_KEY",
        "RADIUS_API_KEY",
        "TOGETHER_API_KEY",
        "XAI_API_KEY",
        "XIAOMI_API_KEY",
        "XIAOMI_TOKEN_PLAN_AMS_API_KEY",
        "XIAOMI_TOKEN_PLAN_CN_API_KEY",
        "XIAOMI_TOKEN_PLAN_SGP_API_KEY",
        "ZAI_API_KEY",
        "ZAI_CODING_CN_API_KEY",
    }
)
_STRIPPED_ENVIRONMENT_VARIABLES: Final = _CREDENTIAL_ENVIRONMENT_VARIABLES | {
    "MNGR_AGENT_STATE_DIR"
}


class PiRunOutcome(BaseModel):
    """What one ``pi --mode json`` run answered."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="The last assistant message's text")
    usage: AIUsage = Field(
        description="Token counts summed over every assistant message"
    )
    cost_usd: float = Field(
        description="Dollars pi priced the run at, summed over every assistant message"
    )
    events: list[dict[str, object]] = Field(description="Every JSONL event, in order")


class _PiCost(BaseModel):
    """The cost block of a pi message's usage."""

    model_config = ConfigDict(extra="ignore")

    total: float = 0.0


class _PiUsage(BaseModel):
    """The token counts and cost of one pi message."""

    model_config = ConfigDict(extra="ignore")

    input: int = 0
    output: int = 0
    cache_read: int = Field(default=0, alias="cacheRead")
    cache_write: int = Field(default=0, alias="cacheWrite")
    cost: _PiCost = Field(default_factory=_PiCost)


class _PiContentBlock(BaseModel):
    """One block of a pi message's content."""

    model_config = ConfigDict(extra="ignore")

    type: str
    text: str | None = None


class _PiMessage(BaseModel):
    """A message in pi's event stream."""

    model_config = ConfigDict(extra="ignore")

    role: str
    content: str | list[_PiContentBlock] = ""
    usage: _PiUsage = Field(default_factory=_PiUsage)
    stop_reason: str | None = Field(default=None, alias="stopReason")
    error_message: str | None = Field(default=None, alias="errorMessage")


class _PiEvent(BaseModel):
    """One line of ``pi --mode json`` output."""

    model_config = ConfigDict(extra="ignore")

    type: str
    message: _PiMessage | None = None


def pi_completion_argv(
    *, provider_id: str, model: str, system_prompt_path: Path, effort: AIEffort
) -> list[str]:
    """A tool-less, sessionless run with ``system_prompt_path``'s text in place of pi's own prompt and no project context."""
    return [
        "pi",
        "--mode",
        "json",
        "--no-session",
        "--no-tools",
        "--no-context-files",
        "--no-extensions",
        "--no-skills",
        "--no-prompt-templates",
        "--no-approve",
        "--thinking",
        effort.value,
        "--provider",
        provider_id,
        "--model",
        model,
        "--system-prompt",
        str(system_prompt_path),
    ]


def pi_task_argv(
    *,
    provider_id: str,
    model: str,
    instructions_path: Path | None,
    # None for pi's default thinking level
    effort: AIEffort | None = None,
) -> list[str]:
    """A sessionless run with pi's default tools and the working directory's ``AGENTS.md``, plus any instructions file."""
    return [
        "pi",
        "--mode",
        "json",
        "--no-session",
        "--no-extensions",
        "--no-skills",
        "--no-prompt-templates",
        "--no-approve",
        *(["--thinking", effort.value] if effort is not None else []),
        "--provider",
        provider_id,
        "--model",
        model,
        *(
            ["--append-system-prompt", str(instructions_path)]
            if instructions_path is not None
            else []
        ),
    ]


def pi_environment(
    account_dir: Path, base_environment: Mapping[str, str]
) -> dict[str, str]:
    """``base_environment`` with pi bound to ``account_dir`` and no provider credential to run on instead."""
    environment = {
        name: value
        for name, value in base_environment.items()
        if name not in _STRIPPED_ENVIRONMENT_VARIABLES
        and not name.startswith(_CREDENTIAL_ENVIRONMENT_PREFIXES)
    }
    return {**environment, PI_AGENT_DIR_ENV_VAR: str(account_dir)}


def _decode_event(line: str) -> tuple[dict[str, object], _PiEvent]:
    try:
        decoded = json.loads(line)
    except json.JSONDecodeError as e:
        raise ProviderCallError(
            f"pi printed a line that is not an event: {line[:_LINE_DETAIL_CHARS]!r}"
        ) from e
    try:
        event = _PiEvent.model_validate(decoded)
    except ValidationError as e:
        raise ProviderCallError(
            f"pi printed a line that is not an event: {line[:_LINE_DETAIL_CHARS]!r}"
        ) from e
    return decoded, event


def _message_text(message: _PiMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "\n".join(
        block.text
        for block in message.content
        if block.type == _TEXT_BLOCK and block.text
    )


def parse_pi_json_output(stdout: str) -> PiRunOutcome:
    """The last assistant message's text, with usage and cost summed over every assistant message pi printed."""
    # Records end at LF only: U+2028, U+2029 and U+0085 can sit raw inside a JSON string
    lines = (line.removesuffix("\r") for line in stdout.split("\n"))
    decoded_events = [_decode_event(line) for line in lines if line.strip()]
    assistant_messages = [
        event.message
        for _, event in decoded_events
        if event.type == _MESSAGE_END_EVENT
        and event.message is not None
        and event.message.role == _ASSISTANT_ROLE
    ]
    if not assistant_messages:
        raise ProviderCallError("pi gave no answer")

    # The last message is the answer; an earlier failed attempt pi retried is not the run's failure
    last = assistant_messages[-1]
    if last.stop_reason in _FAILED_STOP_REASONS:
        raise provider_call_error(
            f"pi's model call failed: {last.error_message or last.stop_reason}",
            classify_pi_failure(last.error_message or ""),
        )
    text = _message_text(last)
    if not text.strip():
        raise ProviderCallError("pi gave no answer")
    usage = AIUsage(
        input_tokens=sum(message.usage.input for message in assistant_messages),
        output_tokens=sum(message.usage.output for message in assistant_messages),
        cache_read_tokens=sum(
            message.usage.cache_read for message in assistant_messages
        ),
        cache_write_tokens=sum(
            message.usage.cache_write for message in assistant_messages
        ),
    )
    return PiRunOutcome(
        text=text,
        usage=usage,
        cost_usd=sum(message.usage.cost.total for message in assistant_messages),
        events=[decoded for decoded, _ in decoded_events],
    )


def run_pi(
    argv: Sequence[str],
    *,
    prompt_text: str,
    account_dir: Path,
    working_dir: Path,
    timeout_seconds: float,
) -> PiRunOutcome:
    """Run pi with the prompt on stdin, then closed, and parse its JSON events."""
    try:
        finished = run_in_own_process_group(
            argv,
            input_text=prompt_text,
            env=pi_environment(account_dir, os.environ),
            cwd=str(working_dir),
            timeout_seconds=timeout_seconds,
        )
    except subprocess.TimeoutExpired as e:
        raise ProviderTimeoutError(f"pi did not finish within {e.timeout:g}s") from e
    except OSError as e:
        raise ProviderCallError(f"could not start pi: {e}") from e
    if finished.returncode != 0:
        raise _exit_error(finished)
    return parse_pi_json_output(finished.stdout)


def _exit_error(finished: subprocess.CompletedProcess[str]) -> ProviderCallError:
    """The error a pi that exited non-zero raises: the failure its stdout records, then the end of its stderr.

    With nothing on stdout, or an answer there, the end of its stderr says what failed, else the
    end of its stdout. The recorded failure's kind wins, and stderr's decides when it names none.
    """
    prefix = f"pi exited {finished.returncode}"
    stderr_tail = finished.stderr.strip()[-_STDERR_DETAIL_CHARS:]
    stderr_kind = classify_pi_failure(stderr_tail)
    stdout = finished.stdout.strip()
    if stdout:
        try:
            parse_pi_json_output(finished.stdout)
        except ProviderCallError as e:
            stderr_suffix = f"; stderr: {stderr_tail}" if stderr_tail else ""
            return provider_call_error(
                f"{prefix}: {e}{stderr_suffix}", e.kind or stderr_kind
            )
    detail = stderr_tail or stdout[-_STDERR_DETAIL_CHARS:] or "no output"
    return provider_call_error(f"{prefix}: {detail}", stderr_kind)


def pi_complete(
    prompt: str,
    *,
    system: str,
    provider_id: str,
    model: str,
    account_dir: Path,
    timeout_seconds: float,
    effort: AIEffort,
) -> PiRunOutcome:
    """One tool-less pi completion from an empty directory, with ``system`` in place of pi's own prompt."""
    with tempfile.TemporaryDirectory(prefix="pi_") as scratch:
        system_prompt_path = Path(scratch, _SYSTEM_PROMPT_FILENAME)
        system_prompt_path.write_text(system, encoding="utf-8")
        working_dir = Path(scratch, "cwd")
        working_dir.mkdir()
        return run_pi(
            pi_completion_argv(
                provider_id=provider_id,
                model=model,
                system_prompt_path=system_prompt_path,
                effort=effort,
            ),
            prompt_text=prompt,
            account_dir=account_dir,
            working_dir=working_dir,
            timeout_seconds=timeout_seconds,
        )


def pi_run_task(
    prompt: str,
    *,
    instructions: str | None,
    provider_id: str,
    model: str,
    account_dir: Path,
    working_dir: Path,
    timeout_seconds: float,
    effort: AIEffort | None = None,
) -> PiRunOutcome:
    """One pi task with its default tools in ``working_dir``, ``instructions`` appended to its system prompt."""
    with tempfile.TemporaryDirectory(prefix="pi_") as scratch:
        instructions_path: Path | None = None
        if instructions is not None:
            instructions_path = Path(scratch, _INSTRUCTIONS_FILENAME)
            instructions_path.write_text(instructions, encoding="utf-8")
        return run_pi(
            pi_task_argv(
                provider_id=provider_id,
                model=model,
                instructions_path=instructions_path,
                effort=effort,
            ),
            prompt_text=prompt,
            account_dir=account_dir,
            working_dir=working_dir,
            timeout_seconds=timeout_seconds,
        )


# The effort a completion naming none runs at: pi's own default thinks
_COMPLETION_EFFORT: Final = AIEffort.OFF


def _answer(outcome: PiRunOutcome, effort: AIEffort | None) -> HarnessAnswer:
    return HarnessAnswer(
        text=outcome.text,
        usage=outcome.usage,
        cost_usd=outcome.cost_usd,
        model=None,
        effort=effort,
        raw={"events": outcome.events},
    )


class PiRunner(FrozenModel, HarnessRunner):
    """pi on an account folder's key for one provider; pi has no default model, so every run names one.

    A completion naming no effort runs with thinking off, since pi's own default thinks.
    """

    provider_id: str = Field(
        description="pi's id of the provider the key is for, e.g. groq"
    )

    def _model(self, model: str | None) -> str:
        if model is None:
            raise ModelRequiredError(f"a pi run on {self.provider_id} needs a model")
        return model

    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        effort = _COMPLETION_EFFORT if completion.effort is None else completion.effort
        outcome = pi_complete(
            completion.prompt,
            system=completion.system,
            provider_id=self.provider_id,
            model=self._model(completion.model),
            account_dir=completion.account_dir,
            timeout_seconds=completion.timeout_seconds,
            effort=effort,
        )
        return _answer(outcome, effort)

    def run_task(self, task: HarnessTask) -> HarnessAnswer:
        outcome = pi_run_task(
            task.prompt,
            instructions=task.instructions,
            provider_id=self.provider_id,
            model=self._model(task.model),
            account_dir=task.account_dir,
            working_dir=task.working_dir,
            timeout_seconds=task.timeout_seconds,
            effort=task.effort,
        )
        return _answer(outcome, task.effort)
