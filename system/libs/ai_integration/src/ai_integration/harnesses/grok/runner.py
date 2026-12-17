import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_integration.data_types import AIEffort, AIUsage
from ai_integration.effort import none_spelled_effort_value
from ai_integration.errors import ProviderCallError, ProviderTimeoutError
from ai_integration.failures import provider_call_error
from ai_integration.harnesses.grok.failures import classify_grok_failure
from ai_integration.harnesses.process import run_in_own_process_group
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessRunner,
    HarnessTask,
)

# The sign-in of an account folder, which grok reads and refreshes in place through GROK_AUTH_PATH
GROK_AUTH_FILENAME: Final = "auth.json"
# The account's grok settings, consent answers included, copied into each call's home
GROK_CONFIG_FILENAME: Final = "config.toml"
GROK_AUTH_PATH_ENV_VAR: Final = "GROK_AUTH_PATH"
_GROK_HOME_ENV_VAR: Final = "GROK_HOME"
_CHANGELOG_OFFLINE_ENV_VAR: Final = "GROK_CHANGELOG_OFFLINE"
_CODEX_SESSIONS_ENV_VAR: Final = "GROK_CODEX_SESSIONS_ENABLED"
# Off, a saved pasted key does not sign grok in
_SIGN_IN_CHOOSER_ENV_VAR: Final = "GROK_SIGN_IN_CHOOSER"
# grok's switches for what it reads from Claude's and Cursor's config, one per source and cell:
# GROK_CLAUDE_SKILLS_ENABLED, ..., GROK_CURSOR_SESSIONS_ENABLED
_COMPAT_SOURCES: Final = ("CLAUDE", "CURSOR")
_COMPAT_CELL_NAMES: Final = (
    "skills",
    "rules",
    "agents",
    "mcps",
    "hooks",
    "sessions",
)
_NO_OPEN_BROWSER_ENV_VAR: Final = "NO_OPEN_BROWSER"
# grok takes a key from XAI_API_KEY, and credentials, endpoints and config from its GROK_* and CURSOR_* variables
_XAI_API_KEY_ENV_VAR: Final = "XAI_API_KEY"
_AMBIENT_ENV_VAR_PREFIXES: Final = ("GROK_", "CURSOR_")
_AGENT_STATE_DIR_ENV_VAR: Final = "MNGR_AGENT_STATE_DIR"
_SYSTEM_PROMPT_FILENAME: Final = "system-prompt.txt"
# The MCP tools grok keeps beside a --tools list: allowing one of them and removing all of them leaves no tool
_MCP_META_TOOL_NAMES: Final = (
    "CallMcpTool",
    "GetMcpTools",
    "ListMcpResources",
    "FetchMcpResource",
)
_END_TURN_STOP_REASON: Final = "end_turn"
_ERROR_RESULT_TYPE: Final = "error"
_STDERR_DETAIL_CHARS: Final = 500
_LINE_DETAIL_CHARS: Final = 200


class GrokRunOutcome(BaseModel):
    """What one ``grok -p --output-format json`` run answered."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="The answer")
    usage: AIUsage | None = Field(
        description="Token counts; None when grok reported none"
    )
    model: str | None = Field(
        description="The one model grok reports the run used; None when it names none or several"
    )
    envelope: dict[str, object] = Field(
        description="The JSON result grok printed, verbatim"
    )


class _GrokUsage(BaseModel):
    """The token counts grok's result reports; ``input_tokens`` excludes cache reads and writes."""

    model_config = ConfigDict(extra="ignore")

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


class _GrokResult(BaseModel):
    """The object ``grok -p --output-format json`` prints: a result, or an error with its message."""

    model_config = ConfigDict(extra="ignore")

    type: str | None = None
    stop_reason: str | None = Field(default=None, alias="stopReason")
    is_error: bool = False
    result: str | None = None
    message: str | None = None
    usage: _GrokUsage | None = None
    model_usage: dict[str, object] = Field(default_factory=dict, alias="modelUsage")


def _effort_arguments(effort: AIEffort | None) -> list[str]:
    if effort is None:
        return []
    return ["--reasoning-effort", none_spelled_effort_value(effort)]


def grok_completion_argv(
    *,
    system_prompt_path: Path,
    model: str | None,
    # None for the model's default effort
    effort: AIEffort | None = None,
) -> list[str]:
    """One model turn with no tools and ``system_prompt_path``'s text in place of grok's own prompt; the prompt goes on stdin."""
    return [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--system-prompt-file",
        str(system_prompt_path),
        # Sends the prompt without grok's own tags around it
        "--verbatim",
        "--tools",
        _MCP_META_TOOL_NAMES[0],
        "--disallowed-tools",
        ",".join(_MCP_META_TOOL_NAMES),
        "--disable-web-search",
        "--max-turns",
        "1",
        *(["--model", model] if model is not None else []),
        *_effort_arguments(effort),
    ]


def grok_task_argv(
    *,
    model: str | None,
    # None for the model's default effort
    effort: AIEffort | None = None,
) -> list[str]:
    """A run with grok's default tools, each approved, in the working directory; the prompt goes on stdin."""
    return [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--always-approve",
        *(["--model", model] if model is not None else []),
        *_effort_arguments(effort),
    ]


def is_ambient_grok_variable(name: str) -> bool:
    """Whether grok would read the calling process's variable ``name`` in place of an account's credential or config."""
    return name == _XAI_API_KEY_ENV_VAR or name.startswith(_AMBIENT_ENV_VAR_PREFIXES)


def grok_environment(
    account_dir: Path, grok_home: Path, base_environment: Mapping[str, str]
) -> dict[str, str]:
    """``base_environment`` with grok on ``grok_home`` and the sign-in of ``account_dir``, isolated from Claude's, Cursor's and Codex's config, and with no ambient grok credential or setting."""
    environment = {
        name: value
        for name, value in base_environment.items()
        if not is_ambient_grok_variable(name) and name != _AGENT_STATE_DIR_ENV_VAR
    }
    return {
        **environment,
        _GROK_HOME_ENV_VAR: str(grok_home),
        _CHANGELOG_OFFLINE_ENV_VAR: "1",
        **{
            f"GROK_{source}_{cell.upper()}_ENABLED": "0"
            for source in _COMPAT_SOURCES
            for cell in _COMPAT_CELL_NAMES
        },
        _CODEX_SESSIONS_ENV_VAR: "0",
        _SIGN_IN_CHOOSER_ENV_VAR: "false",
        _NO_OPEN_BROWSER_ENV_VAR: "1",
        GROK_AUTH_PATH_ENV_VAR: str(
            Path(os.path.abspath(account_dir)) / GROK_AUTH_FILENAME
        ),
    }


def seed_grok_home(account_dir: Path, grok_home: Path) -> None:
    """Copy the account folder's ``config.toml``, when it has one, into ``grok_home``, an empty home for grok."""
    account_config = account_dir / GROK_CONFIG_FILENAME
    if account_config.is_file():
        shutil.copyfile(account_config, grok_home / GROK_CONFIG_FILENAME)


def _read_result(stdout: str) -> tuple[dict[str, object], _GrokResult] | None:
    try:
        decoded = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(decoded, dict):
        return None
    try:
        return decoded, _GrokResult.model_validate(decoded)
    except ValidationError:
        return None


def parse_grok_output(stdout: str) -> GrokRunOutcome:
    """The answer of a ``grok -p --output-format json`` run whose turn ended on ``end_turn``, with its usage when grok reports it."""
    found = _read_result(stdout)
    if found is None:
        raise ProviderCallError(
            f"grok printed no result: {stdout.strip()[-_LINE_DETAIL_CHARS:]!r}"
        )
    decoded, result = found
    if result.type == _ERROR_RESULT_TYPE:
        message = result.message or ""
        raise provider_call_error(
            f"grok failed: {message or 'no error reported'}",
            classify_grok_failure(finish_reason="", error_details=message),
        )
    answer = (result.result or "").strip()
    # A refusal or a cut-off at the token limit reports a success that did not end on end_turn
    if result.is_error or result.stop_reason != _END_TURN_STOP_REASON or not answer:
        details = f": {answer[-_LINE_DETAIL_CHARS:]}" if answer else ""
        # Only an error result's text is grok's; a cut-off or refused success's is the model's prose
        raise provider_call_error(
            f"grok gave no answer (stopReason={result.stop_reason!r}){details}",
            classify_grok_failure(
                finish_reason=result.stop_reason or "",
                error_details=answer if result.is_error else "",
            ),
        )
    usage = (
        AIUsage(
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            cache_read_tokens=result.usage.cache_read_input_tokens,
            cache_write_tokens=result.usage.cache_creation_input_tokens,
        )
        if result.usage is not None
        else None
    )
    models = list(result.model_usage)
    return GrokRunOutcome(
        text=answer,
        usage=usage,
        model=models[0] if len(models) == 1 else None,
        envelope=decoded,
    )


def _exit_error(finished: subprocess.CompletedProcess[str]) -> ProviderCallError:
    """The error a grok that exited non-zero raises: its error object's message or its error result's text, then the end of its stderr, read with the result's stop reason."""
    stderr_tail = finished.stderr.strip()[-_STDERR_DETAIL_CHARS:]
    found = _read_result(finished.stdout)
    result = found[1] if found is not None else None
    # Only an error result's text is grok's; a cut-off or refused success's is the model's prose
    message = (
        result.message or (result.result if result.is_error else None)
        if result is not None
        else None
    )
    if message and stderr_tail:
        detail = f"{message}; stderr: {stderr_tail}"
    else:
        detail = message or stderr_tail or "no output"
    return provider_call_error(
        f"grok exited {finished.returncode}: {detail}",
        classify_grok_failure(
            finish_reason=(result.stop_reason or "") if result is not None else "",
            error_details=detail,
        ),
    )


def run_grok(
    argv: Sequence[str],
    *,
    prompt_text: str,
    account_dir: Path,
    working_dir: Path,
    timeout_seconds: float,
) -> GrokRunOutcome:
    """Run grok in print mode with the prompt on stdin, then closed, and parse its JSON result.

    grok runs under a temporary home, deleted with everything grok wrote there once the run ends. The home
    holds a copy of the account's ``config.toml``; grok reads and refreshes the account's sign-in in place.
    """
    with tempfile.TemporaryDirectory(prefix="grok_home_") as home:
        grok_home = Path(home)
        seed_grok_home(account_dir, grok_home)
        try:
            finished = run_in_own_process_group(
                argv,
                input_text=prompt_text,
                env=grok_environment(account_dir, grok_home, os.environ),
                cwd=str(working_dir),
                timeout_seconds=timeout_seconds,
            )
        except subprocess.TimeoutExpired as e:
            raise ProviderTimeoutError(
                f"grok did not finish within {e.timeout:g}s"
            ) from e
        except OSError as e:
            raise ProviderCallError(f"could not start grok: {e}") from e
    if finished.returncode != 0:
        raise _exit_error(finished)
    return parse_grok_output(finished.stdout)


def grok_complete(
    prompt: str,
    *,
    system: str,
    model: str | None,
    account_dir: Path,
    timeout_seconds: float,
    effort: AIEffort | None = None,
) -> GrokRunOutcome:
    """One tool-less grok turn from an empty directory, ``system`` in place of grok's own prompt and leading the prompt."""
    with tempfile.TemporaryDirectory(prefix="grok_") as scratch:
        system_prompt_path = Path(scratch, _SYSTEM_PROMPT_FILENAME)
        system_prompt_path.write_text(system, encoding="utf-8")
        working_dir = Path(scratch, "cwd")
        working_dir.mkdir()
        # grok 2.0.15 ignored a replaced system prompt on grok-4.7 over Cursor-managed inference, warning on stderr
        return run_grok(
            grok_completion_argv(
                system_prompt_path=system_prompt_path, model=model, effort=effort
            ),
            prompt_text=f"{system}\n\n{prompt}",
            account_dir=account_dir,
            working_dir=working_dir,
            timeout_seconds=timeout_seconds,
        )


def grok_run_task(
    prompt: str,
    *,
    instructions: str | None,
    model: str | None,
    account_dir: Path,
    working_dir: Path,
    timeout_seconds: float,
    effort: AIEffort | None = None,
) -> GrokRunOutcome:
    """One grok task with every tool approved in ``working_dir``, ``instructions`` leading the prompt."""
    return run_grok(
        grok_task_argv(model=model, effort=effort),
        prompt_text=f"{instructions}\n\n{prompt}" if instructions else prompt,
        account_dir=account_dir,
        working_dir=working_dir,
        timeout_seconds=timeout_seconds,
    )


def _answer(outcome: GrokRunOutcome, effort: AIEffort | None) -> HarnessAnswer:
    return HarnessAnswer(
        text=outcome.text,
        usage=outcome.usage,
        cost_usd=None,
        model=outcome.model,
        effort=effort,
        raw=outcome.envelope,
    )


class GrokRunner(FrozenModel, HarnessRunner):
    """``grok -p`` on an account folder's sign-in, from a temporary home holding a copy of its config."""

    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        outcome = grok_complete(
            completion.prompt,
            system=completion.system,
            model=completion.model,
            account_dir=completion.account_dir,
            timeout_seconds=completion.timeout_seconds,
            effort=completion.effort,
        )
        return _answer(outcome, completion.effort)

    def run_task(self, task: HarnessTask) -> HarnessAnswer:
        outcome = grok_run_task(
            task.prompt,
            instructions=task.instructions,
            model=task.model,
            account_dir=task.account_dir,
            working_dir=task.working_dir,
            timeout_seconds=task.timeout_seconds,
            effort=task.effort,
        )
        return _answer(outcome, task.effort)
