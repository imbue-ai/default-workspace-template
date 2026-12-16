import json
import os
import subprocess
import tempfile
import tomllib
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_integration.data_types import AIUsage
from ai_integration.errors import ProviderCallError, ProviderTimeoutError
from ai_integration.failures import provider_call_error
from ai_integration.harnesses.codex.failures import classify_codex_failure
from ai_integration.harnesses.process import run_in_own_process_group
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessTask,
    HarnessTaskRunner,
)


class CodexSandboxMode(StrEnum):
    """The values of ``codex exec --sandbox``."""

    READ_ONLY = "read-only"
    WORKSPACE_WRITE = "workspace-write"
    DANGER_FULL_ACCESS = "danger-full-access"


# codex's own sandbox cannot run inside the workspace container, which is the isolation boundary
CODEX_TASK_SANDBOX: Final = CodexSandboxMode.DANGER_FULL_ACCESS

_STRIPPED_ENVIRONMENT_VARIABLES: Final = frozenset(
    {"OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "MNGR_AGENT_STATE_DIR"}
)
_CODEX_HOME_ENV_VAR: Final = "CODEX_HOME"
_CODEX_CONFIG_FILENAME: Final = "config.toml"
# codex's own key for the endpoint of its built-in OpenAI provider
_CODEX_BASE_URL_KEY: Final = "openai_base_url"
_URL_SCHEMES: Final = frozenset({"http", "https"})
_STDERR_DETAIL_CHARS: Final = 500
_LINE_DETAIL_CHARS: Final = 200

_ERROR_EVENT: Final = "error"
_ITEM_COMPLETED_EVENT: Final = "item.completed"
_TURN_COMPLETED_EVENT: Final = "turn.completed"
_TURN_FAILED_EVENT: Final = "turn.failed"
_AGENT_MESSAGE_ITEM: Final = "agent_message"


class CodexConfigError(Exception):
    """An account folder's codex config cannot be read, or names an endpoint that is not an http(s) URL."""


class CodexExecOutcome(BaseModel):
    """What one ``codex exec --json`` run answered."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="The last agent message")
    usage: AIUsage = Field(description="Token counts from the completed turn")
    events: list[dict[str, object]] = Field(description="Every JSONL event, in order")


class _CodexUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0


class _CodexItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    text: str | None = None


class _CodexErrorDetail(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: str = ""


class _CodexEvent(BaseModel):
    """One line of ``codex exec --json`` output."""

    model_config = ConfigDict(extra="ignore")

    type: str
    item: _CodexItem | None = None
    usage: _CodexUsage | None = None
    error: _CodexErrorDetail | None = None
    message: str | None = None


def read_codex_base_url(account_dir: Path) -> str | None:
    """The endpoint the account folder's ``config.toml`` names as ``openai_base_url``, without a trailing slash; None when it names none."""
    config_path = account_dir / _CODEX_CONFIG_FILENAME
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise CodexConfigError(
            f"the codex config {config_path} cannot be read: {e}"
        ) from e
    base_url = config.get(_CODEX_BASE_URL_KEY)
    if base_url is None:
        return None
    if not isinstance(base_url, str) or not _is_http_url(base_url.strip()):
        raise CodexConfigError(
            f"the codex config {config_path} names an {_CODEX_BASE_URL_KEY} that is not an http(s) URL"
        )
    return base_url.strip().rstrip("/")


def _is_http_url(text: str) -> bool:
    """Whether ``text`` parses as an http(s) URL with a host."""
    try:
        parts = urlsplit(text)
    except ValueError:
        return False
    return parts.scheme in _URL_SCHEMES and parts.hostname is not None


def codex_exec_argv(
    *,
    model: str | None,
    sandbox_mode: CodexSandboxMode,
    # None for the model's default reasoning effort
    reasoning_effort: str | None = None,
    # None for codex's default endpoint
    base_url: str | None = None,
) -> list[str]:
    """The ``codex exec`` argv; the prompt goes on stdin (``-``), so a prompt starting with ``-`` is never a flag."""
    return [
        "codex",
        "exec",
        *(["--model", model] if model is not None else []),
        *(
            ["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"]
            if reasoning_effort is not None
            else []
        ),
        # --ignore-user-config drops the account's own endpoint, and codex reads none from the environment
        *(
            ["-c", f"{_CODEX_BASE_URL_KEY}={json.dumps(base_url)}"]
            if base_url is not None
            else []
        ),
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        sandbox_mode.value,
        "--color",
        "never",
        "--json",
        "-",
    ]


def codex_exec_environment(
    account_dir: Path, base_environment: Mapping[str, str]
) -> dict[str, str]:
    """``base_environment`` with codex bound to ``account_dir`` and no ambient credential to run on instead."""
    environment = {
        name: value
        for name, value in base_environment.items()
        if name not in _STRIPPED_ENVIRONMENT_VARIABLES
    }
    return {**environment, _CODEX_HOME_ENV_VAR: str(account_dir)}


def _decode_event(line: str) -> tuple[dict[str, object], _CodexEvent]:
    try:
        decoded = json.loads(line)
    except json.JSONDecodeError as e:
        raise ProviderCallError(
            f"codex exec printed a line that is not an event: {line[:_LINE_DETAIL_CHARS]!r}"
        ) from e
    try:
        event = _CodexEvent.model_validate(decoded)
    except ValidationError as e:
        raise ProviderCallError(
            f"codex exec printed a line that is not an event: {line[:_LINE_DETAIL_CHARS]!r}"
        ) from e
    return decoded, event


def parse_codex_exec_output(stdout: str) -> CodexExecOutcome:
    """The answer and usage of a ``codex exec --json`` run; an error a completed turn recovered from is not raised."""
    # Records end at LF only: U+2028, U+2029 and U+0085 can sit raw inside a JSON string
    lines = (line.removesuffix("\r") for line in stdout.split("\n"))
    decoded_events = [_decode_event(line) for line in lines if line.strip()]
    events = [event for _, event in decoded_events]

    # A failed turn, or a turn that never completed, is the run's failure
    failed = next((event for event in events if event.type == _TURN_FAILED_EVENT), None)
    if failed is not None:
        detail = failed.error.message if failed.error is not None else ""
        raise provider_call_error(
            f"codex exec turn failed: {detail}",
            classify_codex_failure(error_tag="", message=detail),
        )
    completed = [event for event in events if event.type == _TURN_COMPLETED_EVENT]
    if not completed:
        error_messages = [
            event.message
            for event in events
            if event.type == _ERROR_EVENT and event.message
        ]
        last_error = error_messages[-1] if error_messages else ""
        suffix = f": {last_error}" if last_error else ""
        raise provider_call_error(
            f"codex exec ended without completing its turn{suffix}",
            classify_codex_failure(error_tag="", message=last_error),
        )

    # The answer is the last agent message, and the usage the last completed turn's
    answers = [
        event.item.text
        for event in events
        if event.type == _ITEM_COMPLETED_EVENT
        and event.item is not None
        and event.item.type == _AGENT_MESSAGE_ITEM
        and event.item.text is not None
    ]
    if not answers or not answers[-1].strip():
        raise ProviderCallError("codex exec gave no answer")
    codex_usage = completed[-1].usage or _CodexUsage()
    usage = AIUsage(
        input_tokens=max(
            codex_usage.input_tokens
            - codex_usage.cached_input_tokens
            - codex_usage.cache_write_input_tokens,
            0,
        ),
        output_tokens=codex_usage.output_tokens,
        cache_read_tokens=codex_usage.cached_input_tokens,
        cache_write_tokens=codex_usage.cache_write_input_tokens,
    )
    return CodexExecOutcome(
        text=answers[-1], usage=usage, events=[decoded for decoded, _ in decoded_events]
    )


def _exit_error(finished: subprocess.CompletedProcess[str]) -> ProviderCallError:
    """The error a run that exited non-zero raises: its failure event's, then the end of its stderr."""
    prefix = f"codex exec exited {finished.returncode}"
    stderr_tail = finished.stderr.strip()[-_STDERR_DETAIL_CHARS:]
    try:
        parse_codex_exec_output(finished.stdout)
    except ProviderCallError as e:
        stderr_suffix = f"; stderr: {stderr_tail}" if stderr_tail else ""
        return provider_call_error(
            f"{prefix}: {e}{stderr_suffix}",
            e.kind or classify_codex_failure(error_tag="", message=stderr_tail),
        )
    return provider_call_error(
        f"{prefix}: {stderr_tail or 'no output'}",
        classify_codex_failure(error_tag="", message=stderr_tail),
    )


def run_codex_exec(
    prompt_text: str,
    *,
    account_dir: Path,
    model: str | None,
    sandbox_mode: CodexSandboxMode,
    working_dir: Path,
    timeout_seconds: float,
    # None for the model's default reasoning effort
    reasoning_effort: str | None = None,
    # None for codex's default endpoint
    base_url: str | None = None,
) -> CodexExecOutcome:
    """Run ``codex exec --json`` on the account with the prompt on stdin, then closed, and parse its events."""
    try:
        finished = run_in_own_process_group(
            codex_exec_argv(
                model=model,
                sandbox_mode=sandbox_mode,
                reasoning_effort=reasoning_effort,
                base_url=base_url,
            ),
            input_text=prompt_text,
            env=codex_exec_environment(account_dir, os.environ),
            cwd=str(working_dir),
            timeout_seconds=timeout_seconds,
        )
    except subprocess.TimeoutExpired as e:
        raise ProviderTimeoutError(
            f"codex exec did not finish within {e.timeout:g}s"
        ) from e
    except OSError as e:
        raise ProviderCallError(f"could not start codex: {e}") from e
    if finished.returncode != 0:
        raise _exit_error(finished)
    return parse_codex_exec_output(finished.stdout)


def _codex_answer(outcome: CodexExecOutcome) -> HarnessAnswer:
    return HarnessAnswer(
        text=outcome.text,
        usage=outcome.usage,
        cost_usd=None,
        raw={"events": outcome.events},
    )


class CodexRunner(FrozenModel, HarnessTaskRunner):
    """``codex exec --json`` on an account folder; codex takes no system prompt, so it leads the prompt."""

    reasoning_effort: str | None = Field(
        default=None, description="The reasoning effort; None for the model's default"
    )
    base_url: str | None = Field(
        default=None,
        description="The endpoint the account's key goes to; None for codex's default",
    )

    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        with tempfile.TemporaryDirectory(prefix="codex_exec_completion_") as isolated:
            outcome = run_codex_exec(
                f"{completion.system}\n\n{completion.prompt}",
                account_dir=completion.account_dir,
                model=completion.model,
                sandbox_mode=CodexSandboxMode.READ_ONLY,
                working_dir=Path(isolated),
                timeout_seconds=completion.timeout_seconds,
                reasoning_effort=self.reasoning_effort,
                base_url=self.base_url,
            )
        return _codex_answer(outcome)

    def run_task(self, task: HarnessTask) -> HarnessAnswer:
        outcome = run_codex_exec(
            f"{task.instructions}\n\n{task.prompt}"
            if task.instructions
            else task.prompt,
            account_dir=task.account_dir,
            model=task.model,
            sandbox_mode=CODEX_TASK_SANDBOX,
            working_dir=task.working_dir,
            timeout_seconds=task.timeout_seconds,
            reasoning_effort=self.reasoning_effort,
            base_url=self.base_url,
        )
        return _codex_answer(outcome)
