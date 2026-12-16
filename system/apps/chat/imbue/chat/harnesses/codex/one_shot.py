"""Codex's one-shot completion: ``codex exec`` on the account's model of the asked size, bound to the account folder.

The model comes from the account's own model list, not a fixed id: model lists differ by
subscription and change between releases. The newest model of the tier's family the account offers
is used ("luna" for the small tier, "terra" for the medium one), at its lowest reasoning effort
unless the call is allowed to think; an account offering none runs on its default model.
"""

import re
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from ai_integration.errors import AICallError
from ai_integration.errors import ProviderTimeoutError
from ai_integration.harnesses.codex.runner import CodexConfigError
from ai_integration.harnesses.codex.runner import CodexSandboxMode
from ai_integration.harnesses.codex.runner import read_codex_base_url
from ai_integration.harnesses.codex.runner import run_codex_exec
from loguru import logger as _loguru_logger
from pydantic import Field

from imbue.chat.harnesses.codex.account_models import AccountModelProbeError
from imbue.chat.harnesses.codex.account_models import probe_codex_account_models
from imbue.chat.harnesses.codex.model import codex_model_options_path
from imbue.chat.harnesses.codex.model import read_codex_model_options
from imbue.chat.harnesses.codex.model import write_codex_model_options
from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.harnesses.one_shot import answer_on_first_model
from imbue.chat.harnesses.one_shot import describe_model_name
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.mngr_codex.app_server_client import CodexModel

logger = _loguru_logger

# The family of OpenAI's model of each size across versions: the small, cheap one ("gpt-6-luna") and the
# efficient one a step above it ("gpt-6.1-terra").
_MODEL_FAMILY_BY_TIER: Final[Mapping[OneShotModelTier, str]] = {
    OneShotModelTier.SMALL: "luna",
    OneShotModelTier.MEDIUM: "terra",
}
# Cheapest first; an effort outside this list is never chosen.
_EFFORT_LADDER: Final[tuple[str, ...]] = ("none", "minimal", "low", "medium", "high", "xhigh")
# The effort a call that is allowed to think runs at: codex takes an effort, not a count of tokens.
_THINKING_EFFORT: Final = "medium"
_SLOW_WARNING_SECONDS: Final = 15.0


class CodexOneShotChoice(FrozenModel):
    """The model and effort a one-shot call runs on; None for either leaves the account's default."""

    model: str | None = Field(default=None, description="The model id, or None for the account's default model")
    effort: str | None = Field(default=None, description="The reasoning effort, or None for the model's default")


@pure
def _version_of(model_id: str) -> tuple[int, ...]:
    """The dotted version in a model id ("gpt-5.6-luna" -> (5, 6)); () when it has none."""
    for part in model_id.split("-"):
        if re.fullmatch(r"\d+(\.\d+)*", part):
            return tuple(int(number) for number in part.split("."))
    return ()


@pure
def _cheapest_effort(model: CodexModel) -> str | None:
    offered = {option.reasoning_effort for option in model.supported_reasoning_efforts}
    return next((effort for effort in _EFFORT_LADDER if effort in offered), None)


@pure
def _effort_on(model: CodexModel, is_thinking_allowed: bool) -> str | None:
    """The effort a call runs ``model`` at: ``_THINKING_EFFORT`` when it may think and the model offers that,
    else the lowest the model offers."""
    offered = {option.reasoning_effort for option in model.supported_reasoning_efforts}
    if is_thinking_allowed and _THINKING_EFFORT in offered:
        return _THINKING_EFFORT
    return _cheapest_effort(model)


@pure
def choose_codex_one_shot_model(
    models: tuple[CodexModel, ...], model_tier: OneShotModelTier, thinking_token_allowance: int | None
) -> CodexOneShotChoice:
    """The newest model of the tier's family in ``models``, else the account's default model; at its lowest effort,
    or at ``_THINKING_EFFORT`` for a call allowed to think."""
    is_thinking_allowed = bool(thinking_token_allowance)
    family = _MODEL_FAMILY_BY_TIER[model_tier]
    family_models = [model for model in models if family in model.model.lower().split("-")]
    if family_models:
        newest = max(family_models, key=lambda model: _version_of(model.model))
        return CodexOneShotChoice(model=newest.model, effort=_effort_on(newest, is_thinking_allowed))
    default_model = next((model for model in models if model.is_default), None)
    return CodexOneShotChoice(effort=None if default_model is None else _effort_on(default_model, is_thinking_allowed))


def _account_models(account_dir: Path) -> tuple[CodexModel, ...]:
    """The models the account offers: what was last read of it, else a fresh read (kept for next time)."""
    options_path = codex_model_options_path(account_dir)
    models = read_codex_model_options(options_path)
    if models:
        return models
    try:
        models = probe_codex_account_models(account_dir)
    except AccountModelProbeError as e:
        logger.debug("Could not read the models of the codex account at {}: {}", account_dir, e)
        return ()
    if models:
        write_codex_model_options(options_path, models)
    return models


def _account_base_url(account_dir: Path) -> str | None:
    """The endpoint the account folder names for its key; None, logged, when its config cannot be read or names no http(s) URL."""
    try:
        return read_codex_base_url(account_dir)
    except CodexConfigError as e:
        logger.warning("Calling the codex account at {} without an endpoint: {}", account_dir, e)
        return None


class CodexOneShotCompletion(OneShotCompletion):
    """Runs ``codex exec`` from an empty directory with no tools that can write, and no session kept."""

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
        """The answer on the account's model of the tier; on the default model when that one is refused."""
        choice = choose_codex_one_shot_model(_account_models(account_dir), model_tier, thinking_token_allowance)
        base_url = _account_base_url(account_dir)
        # codex exec takes no system prompt of its own, so the instructions lead the prompt.
        full_prompt = f"{system_prompt}\n\n{prompt}"
        # The model list read earlier may name a model the account no longer offers.
        choices = (choice,) if choice.model is None else (choice, CodexOneShotChoice())
        return answer_on_first_model(
            choices,
            lambda each: self._complete_on(each, account_dir, base_url, full_prompt, timeout_seconds),
            lambda each: describe_model_name(each.model),
        )

    def _complete_on(
        self, choice: CodexOneShotChoice, account_dir: Path, base_url: str | None, prompt: str, timeout_seconds: float
    ) -> str:
        started_at = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="chat_one_shot_") as isolated_dir:
                outcome = run_codex_exec(
                    prompt,
                    account_dir=account_dir,
                    model=choice.model,
                    sandbox_mode=CodexSandboxMode.READ_ONLY,
                    working_dir=Path(isolated_dir),
                    timeout_seconds=timeout_seconds,
                    reasoning_effort=choice.effort,
                    base_url=base_url,
                )
        # Ahead of OSError, which a ProviderTimeoutError (a TimeoutError) also is.
        except ProviderTimeoutError as e:
            raise OneShotCompletionTimeoutError(str(e)) from e
        except AICallError as e:
            raise OneShotCompletionError(str(e)) from e
        except OSError as e:
            raise OneShotCompletionError(f"codex exec could not run: {e}") from e
        elapsed_seconds = time.monotonic() - started_at
        if elapsed_seconds > _SLOW_WARNING_SECONDS:
            logger.warning("codex one-shot completion took {:.1f}s", elapsed_seconds)
        return outcome.text.strip()
