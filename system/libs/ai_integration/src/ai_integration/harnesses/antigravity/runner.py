import json
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from ai_integration.data_types import AIEffort, AIUsage
from ai_integration.errors import ProviderCallError, ProviderTimeoutError
from ai_integration.failures import provider_call_error
from ai_integration.harnesses.antigravity.failures import classify_agy_failure
from ai_integration.harnesses.process import run_in_own_process_group
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessRunner,
    HarnessTask,
)

_HOME_ENV_VAR: Final = "HOME"
_PWD_ENV_VAR: Final = "PWD"
_AGY_DISABLE_AUTO_UPDATE_ENV_VAR: Final = "AGY_CLI_DISABLE_AUTO_UPDATE"
# The variables agy 1.5.8 reads for another sign-in, gateway or Cloud project; agy runs on the account's
# own credential only without them, as a Cloud project and location outrank even an exported Gemini API key
AGY_CREDENTIAL_ENVIRONMENT_VARIABLES: Final = frozenset(
    {
        "AGY_ACP_ENABLE_GATEWAY_AUTH",
        "AGY_ADC_AUTH",
        "AGY_CDE_SEAMLESS_AUTH",
        "AGY_LLM_GATEWAY_CA_CERT",
        "AGY_LLM_GATEWAY_MODELS",
        "AGY_LLM_GATEWAY_URL",
        "CLOUDSDK_CONFIG",
        "CLOUDSDK_CORE_ACCOUNT",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_QUOTA_PROJECT",
        "GOOGLE_GEMINI_BASE_URL",
        "GOOGLE_GENAI_USE_ENTERPRISE",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_VERTEX_BASE_URL",
    }
)
_STRIPPED_ENVIRONMENT_VARIABLES: Final = AGY_CREDENTIAL_ENVIRONMENT_VARIABLES | {
    "MNGR_AGENT_STATE_DIR"
}
# agy's Default mode, with every command and file edit asking for an approval no one can give
_COMPLETION_SETTINGS: Final[Mapping[str, str]] = MappingProxyType(
    {"agentMode": "", "toolPermission": "strict"}
)
# The setting that has agy call the Gemini API with the key in GEMINI_API_KEY; agy ignores the key without it
AGY_GEMINI_KEY_SETTINGS: Final[Mapping[str, str]] = MappingProxyType(
    {"modelProvider": "gemini"}
)
GEMINI_API_KEY_ENV_VAR: Final = "GEMINI_API_KEY"
# Where agy sends a Gemini API key's calls in place of Google's API: the host root, to which agy adds /v1beta/models/...
GEMINI_BASE_URL_ENV_VAR: Final = "GOOGLE_GEMINI_BASE_URL"
# agy exits 3 when its print timeout expires, and when a turn ends on a model or API failure
_FAILED_TURN_EXIT_CODE: Final = 3
_PRINT_TIMEOUT_FINISHED_REASON: Final = "print_timeout"
# The stderr line agy writes when its print timeout expires, for a run whose stdout holds no result
_PRINT_TIMEOUT_STDERR_PREFIX: Final = "[agy] print timeout"
_SUCCESS_STATUS: Final = "SUCCESS"
_SHUTDOWN_MARGIN_SECONDS: Final = 10.0
# A parent with no dot-prefixed segment, whatever TMPDIR says
_SCRATCH_PARENT: Final = Path("/tmp")
_PROJECT_LINK_NAME: Final = "workspace"
_STDERR_DETAIL_CHARS: Final = 500
_LINE_DETAIL_CHARS: Final = 200
# agy's sign-in under its home; agy rewrites it in place, so a refresh through a link to it reaches the account
AGY_OAUTH_TOKEN_RELATIVE_PATH: Final = Path(
    ".gemini", "antigravity-cli", "antigravity-oauth-token"
)
# The Gemini API key of an account signed in with one, in its account folder. agy reads no key file:
# whatever runs agy on the account exports the key and passes AGY_GEMINI_KEY_SETTINGS. A Google
# sign-in in the same folder outranks the key.
AGY_GEMINI_API_KEY_FILENAME: Final = "gemini_api_key"
# The endpoint that key is sent to in place of Google's API, beside it in the account folder; absent for Google's
# own. It is the host root a proxy serves the Gemini API from, as GOOGLE_GEMINI_BASE_URL takes it.
AGY_GEMINI_BASE_URL_FILENAME: Final = "gemini_base_url"


class AgyRunOutcome(BaseModel):
    """What one ``agy --output-format json`` run answered."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="The response")
    usage: AIUsage = Field(
        description="Token counts; output_tokens includes thinking tokens"
    )
    envelope: dict[str, object] = Field(
        description="The JSON result agy printed, verbatim"
    )


class _AgyUsage(BaseModel):
    """The token counts agy's result reports."""

    model_config = ConfigDict(extra="ignore")

    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0


class _AgyEnvelope(BaseModel):
    """The result ``agy --output-format json`` prints."""

    model_config = ConfigDict(extra="ignore")

    status: str
    response: str = ""
    error: str = ""
    finished_reason: str | None = None
    usage: _AgyUsage = Field(default_factory=_AgyUsage)


def agy_print_timeout_seconds(timeout_seconds: float) -> float:
    """agy's own turn limit: the call's timeout less a shutdown margin, and never under half of it."""
    return max(timeout_seconds - _SHUTDOWN_MARGIN_SECONDS, timeout_seconds / 2)


def read_agy_gemini_api_key(account_dir: Path) -> SecretStr | None:
    """The Gemini API key agy runs on as the account folder ``account_dir``; None when it holds none it can read, or holds a Google sign-in."""
    if (account_dir / AGY_OAUTH_TOKEN_RELATIVE_PATH).exists():
        return None
    try:
        key = (account_dir / AGY_GEMINI_API_KEY_FILENAME).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return SecretStr(key.strip()) if key.strip() else None


def read_agy_gemini_base_url(account_dir: Path) -> str | None:
    """The endpoint the Gemini API key of the account folder ``account_dir`` is sent to; None for Google's API, and for an account agy runs on no key as."""
    if read_agy_gemini_api_key(account_dir) is None:
        return None
    try:
        base_url = (account_dir / AGY_GEMINI_BASE_URL_FILENAME).read_text(
            encoding="utf-8"
        )
    except (OSError, UnicodeDecodeError):
        return None
    return base_url.strip().rstrip("/") or None


def _settings_argument(settings: Mapping[str, str]) -> str:
    return f"--settings={json.dumps(dict(settings), separators=(',', ':'))}"


def _effort_arguments(effort: AIEffort | None) -> list[str]:
    return [f"--effort={effort.value}"] if effort is not None else []


def agy_completion_argv(
    *,
    model: str | None,
    print_timeout_seconds: float,
    # None for the model's default effort
    effort: AIEffort | None = None,
) -> list[str]:
    """A print-mode run in agy's Default mode with strict tool permissions; the prompt goes on stdin."""
    return [
        "agy",
        "--output-format=json",
        "--disable-slash-commands",
        f"--print-timeout={print_timeout_seconds:.3f}s",
        _settings_argument(_COMPLETION_SETTINGS),
        *([f"--model={model}"] if model is not None else []),
        *_effort_arguments(effort),
    ]


def agy_task_argv(
    *,
    model: str | None,
    print_timeout_seconds: float,
    is_on_gemini_key: bool,
    # None for the model's default effort
    effort: AIEffort | None = None,
) -> list[str]:
    """A print-mode run with every tool approved; the prompt goes on stdin."""
    return [
        "agy",
        "--output-format=json",
        "--disable-slash-commands",
        f"--print-timeout={print_timeout_seconds:.3f}s",
        "--dangerously-skip-permissions",
        *([_settings_argument(AGY_GEMINI_KEY_SETTINGS)] if is_on_gemini_key else []),
        *([f"--model={model}"] if model is not None else []),
        *_effort_arguments(effort),
    ]


def agy_environment(
    home_dir: Path,
    run_dir: Path,
    base_environment: Mapping[str, str],
    *,
    gemini_api_key: SecretStr | None,
    gemini_base_url: str | None,
) -> dict[str, str]:
    """``base_environment`` with agy's home set to ``home_dir``, its self-updater off, and no Google credential but ``gemini_api_key``, sent to ``gemini_base_url`` when one is given."""
    environment = {
        name: value
        for name, value in base_environment.items()
        if name not in _STRIPPED_ENVIRONMENT_VARIABLES
    }
    return {
        **environment,
        _HOME_ENV_VAR: str(home_dir),
        _AGY_DISABLE_AUTO_UPDATE_ENV_VAR: "true",
        _PWD_ENV_VAR: str(run_dir),
        **(
            {GEMINI_API_KEY_ENV_VAR: gemini_api_key.get_secret_value()}
            if gemini_api_key is not None
            else {}
        ),
        **(
            {GEMINI_BASE_URL_ENV_VAR: gemini_base_url}
            if gemini_api_key is not None and gemini_base_url is not None
            else {}
        ),
    }


def link_agy_sign_in(account_dir: Path, home_dir: Path) -> None:
    """Link the sign-in of the account folder ``account_dir`` into ``home_dir``, an empty home for agy."""
    token = home_dir / AGY_OAUTH_TOKEN_RELATIVE_PATH
    token.parent.mkdir(parents=True)
    token.symlink_to(Path(os.path.abspath(account_dir / AGY_OAUTH_TOKEN_RELATIVE_PATH)))


def agy_run_dir(working_dir: Path, scratch_dir: Path) -> Path:
    """``working_dir``, or a link to it inside ``scratch_dir`` when a segment of its path starts with a dot."""
    project_dir = Path(os.path.abspath(working_dir))
    if not any(part.startswith(".") for part in project_dir.parts):
        return project_dir
    # agy takes no folder with a dot-prefixed segment as its project, and falls back to its home
    link = scratch_dir / _PROJECT_LINK_NAME
    link.symlink_to(project_dir)
    return link


def _find_envelope(stdout: str) -> tuple[dict[str, object], _AgyEnvelope] | None:
    """The last stdout line that is agy's JSON result, decoded and validated."""
    # Lines end at LF only: U+0085 can sit raw inside a JSON string
    lines = [line.removesuffix("\r") for line in stdout.split("\n")]
    for line in reversed(lines):
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            envelope = _AgyEnvelope.model_validate(decoded)
        except ValidationError:
            continue
        if isinstance(decoded, dict):
            return decoded, envelope
    return None


def parse_agy_output(stdout: str) -> AgyRunOutcome:
    """The response and usage of an ``agy --output-format json`` run that exited 0."""
    found = _find_envelope(stdout)
    if found is None:
        raise ProviderCallError(
            f"agy printed no result: {stdout.strip()[-_LINE_DETAIL_CHARS:]!r}"
        )
    decoded, envelope = found
    if envelope.finished_reason == _PRINT_TIMEOUT_FINISHED_REASON:
        raise ProviderTimeoutError("agy hit its print timeout; its answer is partial")
    if envelope.status != _SUCCESS_STATUS:
        raise provider_call_error(
            f"agy ended with status {envelope.status}: {envelope.error or 'no error reported'}",
            classify_agy_failure(envelope.error),
        )
    if not envelope.response.strip():
        raise ProviderCallError("agy gave no answer")
    usage = AIUsage(
        input_tokens=max(
            envelope.usage.input_tokens - envelope.usage.cache_read_tokens, 0
        ),
        output_tokens=envelope.usage.output_tokens + envelope.usage.thinking_tokens,
        cache_read_tokens=envelope.usage.cache_read_tokens,
        cache_write_tokens=0,
    )
    return AgyRunOutcome(text=envelope.response.strip(), usage=usage, envelope=decoded)


def _hit_print_timeout(stdout: str, stderr: str) -> bool:
    """Whether a run that exited ``_FAILED_TURN_EXIT_CODE`` ended on agy's print timeout rather than a failed call."""
    found = _find_envelope(stdout)
    if found is not None:
        return found[1].finished_reason == _PRINT_TIMEOUT_FINISHED_REASON
    return any(
        line.startswith(_PRINT_TIMEOUT_STDERR_PREFIX) for line in stderr.splitlines()
    )


def _failure_detail(stdout: str, stderr: str) -> str:
    """What a failed run said: its result's error, then the end of its stderr."""
    stderr_tail = stderr.strip()[-_STDERR_DETAIL_CHARS:]
    found = _find_envelope(stdout)
    error = found[1].error if found is not None else ""
    if error and stderr_tail:
        return f"{error}; stderr: {stderr_tail}"
    elif error:
        return error
    else:
        return stderr_tail or "no output"


def run_agy(
    argv: Sequence[str],
    *,
    prompt_text: str,
    account_dir: Path,
    gemini_api_key: SecretStr | None,
    gemini_base_url: str | None,
    run_dir: Path,
    timeout_seconds: float,
) -> AgyRunOutcome:
    """Run agy in print mode with the prompt on stdin, then closed, and parse its JSON result.

    agy runs under a temporary home, deleted with everything agy wrote there once the run ends. The home holds
    only a link to the account's sign-in, or nothing when the run is on ``gemini_api_key``, whose calls go to
    ``gemini_base_url`` when one is given.
    """
    # agy reads a print-mode prompt only from a non-empty stdin; an empty one starts its terminal UI
    if not prompt_text.strip():
        raise ProviderCallError("agy cannot be sent an empty prompt")
    with tempfile.TemporaryDirectory(prefix="agy_home_") as home:
        home_dir = Path(home)
        if gemini_api_key is None:
            link_agy_sign_in(account_dir, home_dir)
        try:
            finished = run_in_own_process_group(
                argv,
                input_text=prompt_text,
                env=agy_environment(
                    home_dir,
                    run_dir,
                    os.environ,
                    gemini_api_key=gemini_api_key,
                    gemini_base_url=gemini_base_url,
                ),
                cwd=str(run_dir),
                timeout_seconds=timeout_seconds,
            )
        except subprocess.TimeoutExpired as e:
            raise ProviderTimeoutError(
                f"agy did not finish within {e.timeout:g}s"
            ) from e
        except OSError as e:
            raise ProviderCallError(f"could not start agy: {e}") from e
    if finished.returncode == _FAILED_TURN_EXIT_CODE and _hit_print_timeout(
        finished.stdout, finished.stderr
    ):
        raise ProviderTimeoutError(
            f"agy hit its print timeout: {_failure_detail(finished.stdout, finished.stderr)}"
        )
    if finished.returncode != 0:
        detail = _failure_detail(finished.stdout, finished.stderr)
        raise provider_call_error(
            f"agy exited {finished.returncode}: {detail}", classify_agy_failure(detail)
        )
    return parse_agy_output(finished.stdout)


def agy_complete(
    prompt: str,
    *,
    system: str,
    model: str | None,
    account_dir: Path,
    timeout_seconds: float,
    effort: AIEffort | None = None,
) -> AgyRunOutcome:
    """One agy turn on the account's sign-in from an empty directory outside the repo, with ``system`` leading the prompt."""
    with tempfile.TemporaryDirectory(prefix="agy_", dir=_SCRATCH_PARENT) as scratch:
        run_dir = Path(scratch, "cwd")
        run_dir.mkdir()
        return run_agy(
            agy_completion_argv(
                model=model,
                print_timeout_seconds=agy_print_timeout_seconds(timeout_seconds),
                effort=effort,
            ),
            prompt_text=f"{system}\n\n{prompt}",
            account_dir=account_dir,
            gemini_api_key=None,
            gemini_base_url=None,
            run_dir=run_dir,
            timeout_seconds=timeout_seconds,
        )


def agy_run_task(
    prompt: str,
    *,
    instructions: str | None,
    model: str | None,
    account_dir: Path,
    gemini_api_key: SecretStr | None,
    gemini_base_url: str | None,
    working_dir: Path,
    timeout_seconds: float,
    effort: AIEffort | None = None,
) -> AgyRunOutcome:
    """One agy task with every tool approved in ``working_dir``, ``instructions`` leading the prompt."""
    with tempfile.TemporaryDirectory(prefix="agy_", dir=_SCRATCH_PARENT) as scratch:
        return run_agy(
            agy_task_argv(
                model=model,
                print_timeout_seconds=agy_print_timeout_seconds(timeout_seconds),
                is_on_gemini_key=gemini_api_key is not None,
                effort=effort,
            ),
            prompt_text=f"{instructions}\n\n{prompt}" if instructions else prompt,
            account_dir=account_dir,
            gemini_api_key=gemini_api_key,
            gemini_base_url=gemini_base_url,
            run_dir=agy_run_dir(working_dir, Path(scratch)),
            timeout_seconds=timeout_seconds,
        )


def _answer(outcome: AgyRunOutcome, effort: AIEffort | None) -> HarnessAnswer:
    return HarnessAnswer(
        text=outcome.text,
        usage=outcome.usage,
        cost_usd=None,
        model=None,
        effort=effort,
        raw=outcome.envelope,
    )


class AgyRunner(FrozenModel, HarnessRunner):
    """agy on an account folder: a completion on its Google sign-in, a task on that or on a Gemini API key.

    A completion on a Gemini API key goes through the Gemini API instead (``litellm_call``), so a runner holding
    one runs no completion.
    """

    gemini_api_key: SecretStr | None = Field(
        default=None,
        description="The Gemini API key a task runs on; None for the sign-in",
    )
    gemini_base_url: str | None = Field(
        default=None,
        description="Where the key's calls go in place of Google's API; None for Google's",
    )

    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        if self.gemini_api_key is not None:
            raise ProviderCallError(
                "agy completes only on a Google sign-in; a completion on a Gemini API key goes through the Gemini API"
            )
        outcome = agy_complete(
            completion.prompt,
            system=completion.system,
            model=completion.model,
            account_dir=completion.account_dir,
            timeout_seconds=completion.timeout_seconds,
            effort=completion.effort,
        )
        return _answer(outcome, completion.effort)

    def run_task(self, task: HarnessTask) -> HarnessAnswer:
        outcome = agy_run_task(
            task.prompt,
            instructions=task.instructions,
            model=task.model,
            account_dir=task.account_dir,
            gemini_api_key=self.gemini_api_key,
            gemini_base_url=self.gemini_base_url,
            working_dir=task.working_dir,
            timeout_seconds=task.timeout_seconds,
            effort=task.effort,
        )
        return _answer(outcome, task.effort)
