"""Claude's one-shot completion: ``claude -p`` on the model of the asked size the account answers on, under its
config dir."""

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from ai_integration.harnesses.claude.runner import ClaudeCLIError
from ai_integration.harnesses.claude.runner import ClaudeCLITimeoutError
from ai_integration.harnesses.claude.runner import claude_p_completion
from loguru import logger as _loguru_logger

from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.harnesses.one_shot import answer_on_first_model
from imbue.chat.harnesses.one_shot import describe_model_name

logger = _loguru_logger

# For each tier, the alias the pinned Claude Code resolves rather than a dated id, so it follows the CLI's own
# idea of the current model of that size; then None, the account's default model, for an account that refuses it.
ONE_SHOT_MODEL_PREFERENCE_BY_TIER: Final[Mapping[OneShotModelTier, tuple[str | None, ...]]] = {
    OneShotModelTier.SMALL: ("haiku", None),
    OneShotModelTier.MEDIUM: ("sonnet", None),
}
_SLOW_WARNING_SECONDS: Final = 15.0


class ClaudeOneShotCompletion(OneShotCompletion):
    """Runs ``claude -p`` from an empty directory, so no project instructions or hooks reach the answer."""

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
        """The answer on the first model of the tier's preference list that gives one."""
        # An account that thinks by default spends most of a short answer's time thinking: measured
        # on Haiku, about 3s with thinking against under 1s without, for the same name. So thinking is
        # off unless the caller allows some. A model that decides for itself how much to think is asked
        # the same way whatever this says.
        max_thinking_tokens = 0 if thinking_token_allowance is None else thinking_token_allowance
        return answer_on_first_model(
            ONE_SHOT_MODEL_PREFERENCE_BY_TIER[model_tier],
            lambda model: self._complete_on(
                model, account_dir, system_prompt, prompt, max_thinking_tokens, timeout_seconds
            ),
            describe_model_name,
        )

    def _complete_on(
        self,
        model: str | None,
        account_dir: Path,
        system_prompt: str,
        prompt: str,
        max_thinking_tokens: int,
        timeout_seconds: float,
    ) -> str:
        started_at = time.monotonic()
        try:
            result = claude_p_completion(
                prompt,
                system=system_prompt,
                model=model,
                strip_mngr_agent_vars=True,
                account_dir=str(account_dir),
                timeout_seconds=timeout_seconds,
                is_prompt_text_outside_argv=True,
                max_thinking_tokens=max_thinking_tokens,
            )
        except ClaudeCLITimeoutError as e:
            raise OneShotCompletionTimeoutError(str(e)) from e
        except ClaudeCLIError as e:
            raise OneShotCompletionError(str(e)) from e
        except OSError as e:
            raise OneShotCompletionError(f"claude -p could not run: {e}") from e
        elapsed_seconds = time.monotonic() - started_at
        if elapsed_seconds > _SLOW_WARNING_SECONDS:
            logger.warning("claude one-shot completion took {:.1f}s", elapsed_seconds)
        return result.text
