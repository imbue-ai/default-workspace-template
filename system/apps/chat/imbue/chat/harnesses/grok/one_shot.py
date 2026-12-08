"""grok's one-shot completion: ``grok -p`` with no tools on the account's credential and default model."""

import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

from imbue.chat.harnesses.grok.account_binding import GrokAccountBinding
from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.concurrency_group.errors import ProcessError
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version
from imbue.imbue_common.pure import pure
from imbue.mngr_grok.grok_config import CONFIG_FILENAME
from imbue.mngr_grok.grok_config import build_pinned_grok_environment

logger = _loguru_logger

# The MCP tools grok keeps beside a `--tools` list: allowing one of them and removing all of them leaves no tool.
_MCP_META_TOOL_NAMES: Final = ("CallMcpTool", "GetMcpTools", "ListMcpResources", "FetchMcpResource")
# The stop reason of a finished answer; a refused or token-limit turn reports subtype "success" too.
_END_TURN_STOP_REASON: Final = "end_turn"
_SLOW_WARNING_SECONDS: Final = 15.0


class _GrokPrintResult(BaseModel):
    """The fields of a ``grok -p --output-format json`` result this reads."""

    model_config = ConfigDict(extra="ignore")

    stop_reason: str | None = Field(default=None, alias="stopReason")
    is_error: bool = False
    result: str | None = None


@pure
def grok_one_shot_argv(system_prompt: str) -> list[str]:
    """The ``grok -p`` argv: one model turn with no tools.

    The prompt goes on stdin, so a message starting with ``-`` is never read as a flag.
    """
    return [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--system-prompt-override",
        system_prompt,
        # Sends the prompt without grok's own tags around it.
        "--verbatim",
        "--tools",
        _MCP_META_TOOL_NAMES[0],
        "--disallowed-tools",
        ",".join(_MCP_META_TOOL_NAMES),
        "--disable-web-search",
        "--max-turns",
        "1",
    ]


def grok_one_shot_env(account_dir: Path, grok_home: Path) -> dict[str, str]:
    """The environment of a grok run on the account at ``account_dir``, with ``grok_home`` as its home."""
    return {
        **GrokAccountBinding().process_env(account_dir),
        **build_pinned_grok_environment(grok_home=grok_home, is_isolated_from_claude_config=True),
    }


@pure
def parse_grok_print_result(stdout: str) -> str:
    """The answer text of a ``grok -p`` JSON result whose turn ended on ``_END_TURN_STOP_REASON``.

    Raises ``OneShotCompletionError`` for any other result (an error, a refusal, a token-limit cut-off) or unreadable
    output.
    """
    try:
        parsed = _GrokPrintResult.model_validate(json.loads(stdout))
    except (ValueError, ValidationError) as e:
        raise OneShotCompletionError(f"grok -p printed no readable result: {e}") from e
    if parsed.is_error or parsed.stop_reason != _END_TURN_STOP_REASON or parsed.result is None:
        raise OneShotCompletionError(f"grok -p returned no answer (stopReason={parsed.stop_reason!r})")
    return parsed.result


class GrokOneShotCompletion(OneShotCompletion):
    """Runs ``grok -p`` from an empty directory, on a grok home that holds a copy of the account's config and goes
    with the call, session and all.

    Every tier runs on the account's default model, the one its chats run on, at that model's own reasoning effort.
    """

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
        started_at = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="chat_one_shot_") as scratch_dir:
            grok_home = Path(scratch_dir) / "home"
            work_dir = Path(scratch_dir) / "work"
            grok_home.mkdir()
            work_dir.mkdir()
            account_config = account_dir / CONFIG_FILENAME
            if account_config.is_file():
                shutil.copyfile(account_config, grok_home / CONFIG_FILENAME)
            try:
                finished = run_local_command_modern_version(
                    command=grok_one_shot_argv(system_prompt),
                    is_checked=False,
                    timeout=timeout_seconds,
                    cwd=work_dir,
                    env=grok_one_shot_env(account_dir, grok_home),
                    name="grok one-shot completion",
                    stdin_bytes=prompt.encode("utf-8"),
                )
            except ProcessError as e:
                raise OneShotCompletionError(f"grok -p could not run: {e}") from e
        elapsed_seconds = time.monotonic() - started_at
        if finished.is_timed_out:
            raise OneShotCompletionTimeoutError(f"grok -p did not answer within {timeout_seconds:.0f}s")
        if finished.returncode != 0:
            raise OneShotCompletionError(f"grok -p exited {finished.returncode}: {finished.stderr.strip()[-300:]}")
        if elapsed_seconds > _SLOW_WARNING_SECONDS:
            logger.warning("grok one-shot completion took {:.1f}s", elapsed_seconds)
        return parse_grok_print_result(finished.stdout)
