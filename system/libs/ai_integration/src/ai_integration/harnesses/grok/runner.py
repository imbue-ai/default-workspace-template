"""``grok -p`` on an account folder: one model turn with no tools, on the account's credential and default model.

Code cannot call a Grok account through ``ai_integration.ai`` (``AIProvider`` names no Grok);
the chat app runs this for its one-shot questions. It imports mngr's grok plugin for the
isolation pins mngr sets on every grok it runs, so nothing on the ``ai_integration.ai`` import
path imports this module.
"""

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr_grok.grok_config import CONFIG_FILENAME, build_pinned_grok_environment
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_integration.errors import ProviderCallError, ProviderTimeoutError
from ai_integration.failures import provider_call_error
from ai_integration.harnesses.grok.failures import classify_grok_failure
from ai_integration.harnesses.process import run_in_own_process_group
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessRunner,
)

# The credential file grok reads and refreshes, in place of the one in its home.
GROK_AUTH_PATH_ENV_VAR: Final = "GROK_AUTH_PATH"
GROK_AUTH_FILENAME: Final = "auth.json"
# Off, `grok login` shows no menu and prints Cursor's sign-in page.
_SIGN_IN_CHOOSER_ENV_VAR: Final = "GROK_SIGN_IN_CHOOSER"
_NO_OPEN_BROWSER_ENV_VAR: Final = "NO_OPEN_BROWSER"
# grok takes a key from XAI_API_KEY, and credentials, endpoints and config from its GROK_* and CURSOR_* variables.
_XAI_API_KEY_ENV_VAR: Final = "XAI_API_KEY"
_AMBIENT_ENV_VAR_PREFIXES: Final = ("GROK_", "CURSOR_")
# The MCP tools grok keeps beside a `--tools` list: allowing one of them and removing all of them leaves no tool.
_MCP_META_TOOL_NAMES: Final = (
    "CallMcpTool",
    "GetMcpTools",
    "ListMcpResources",
    "FetchMcpResource",
)
_END_TURN_STOP_REASON: Final = "end_turn"
_DETAIL_CHARS: Final = 300


def _is_ambient_grok_variable(name: str) -> bool:
    """Whether grok would read the process's own variable ``name`` in place of an account's credential or config."""
    return name == _XAI_API_KEY_ENV_VAR or name.startswith(_AMBIENT_ENV_VAR_PREFIXES)


def grok_account_environment(account_dir: Path) -> dict[str, str]:
    """The variables that put grok on the account folder ``account_dir``: its credential, and the folder as grok's home on the isolation pins mngr sets."""
    return {
        **build_pinned_grok_environment(
            grok_home=account_dir, is_isolated_from_claude_config=True
        ),
        _SIGN_IN_CHOOSER_ENV_VAR: "false",
        _NO_OPEN_BROWSER_ENV_VAR: "1",
        GROK_AUTH_PATH_ENV_VAR: str(account_dir / GROK_AUTH_FILENAME),
    }


def grok_account_process_environment(
    account_dir: Path, base_environment: Mapping[str, str]
) -> dict[str, str]:
    """``base_environment`` without every variable grok would read in place of the account's, then ``grok_account_environment``."""
    return {
        **{
            name: value
            for name, value in base_environment.items()
            if not _is_ambient_grok_variable(name)
        },
        **grok_account_environment(account_dir),
    }


def grok_completion_environment(
    account_dir: Path, grok_home: Path, base_environment: Mapping[str, str]
) -> dict[str, str]:
    """``grok_account_process_environment``, with ``grok_home`` as grok's home in place of the account folder."""
    return {
        **grok_account_process_environment(account_dir, base_environment),
        **build_pinned_grok_environment(
            grok_home=grok_home, is_isolated_from_claude_config=True
        ),
    }


def grok_completion_argv(system: str) -> list[str]:
    """The ``grok -p`` argv: one model turn with no tools.

    The prompt goes on stdin, so a message starting with ``-`` is never read as a flag.
    """
    return [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--system-prompt-override",
        system,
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


class _GrokPrintResult(BaseModel):
    """The fields of a ``grok -p --output-format json`` result this reads."""

    model_config = ConfigDict(extra="ignore")

    stop_reason: str | None = Field(default=None, alias="stopReason")
    is_error: bool = False
    result: str | None = None


def parse_grok_print_result(stdout: str) -> HarnessAnswer:
    """The answer of a ``grok -p`` JSON result whose turn ended on ``end_turn``.

    Raises ``ProviderCallError`` for any other result (an error, a refusal, a token-limit cut-off) or unreadable
    output.
    """
    try:
        decoded = json.loads(stdout)
        parsed = _GrokPrintResult.model_validate(decoded)
    except (ValueError, ValidationError) as e:
        raise ProviderCallError(f"grok -p printed no readable result: {e}") from e
    if (
        parsed.is_error
        or parsed.stop_reason != _END_TURN_STOP_REASON
        or parsed.result is None
    ):
        raise provider_call_error(
            f"grok -p returned no answer (stopReason={parsed.stop_reason!r})",
            classify_grok_failure(
                finish_reason=parsed.stop_reason or "",
                error_details=parsed.result or "",
            ),
        )
    # grok -p reports no token counts.
    return HarnessAnswer(
        text=parsed.result,
        usage=None,
        cost_usd=None,
        raw=decoded if isinstance(decoded, dict) else {},
    )


class GrokRunner(FrozenModel, HarnessRunner):
    """``grok -p`` from a scratch home holding a copy of the account's config, on the account's default model."""

    def complete(self, completion: HarnessCompletion) -> HarnessAnswer:
        if completion.model is not None:
            raise ProviderCallError(
                f"grok -p runs only on the account's default model, not {completion.model}"
            )
        with tempfile.TemporaryDirectory(prefix="grok_completion_") as scratch:
            grok_home = Path(scratch) / "home"
            work_dir = Path(scratch) / "work"
            grok_home.mkdir()
            work_dir.mkdir()
            account_config = completion.account_dir / CONFIG_FILENAME
            if account_config.is_file():
                try:
                    shutil.copyfile(account_config, grok_home / CONFIG_FILENAME)
                except OSError as e:
                    raise ProviderCallError(
                        f"could not copy the account's grok config: {e}"
                    ) from e
            try:
                finished = run_in_own_process_group(
                    grok_completion_argv(completion.system),
                    input_text=completion.prompt,
                    env=grok_completion_environment(
                        completion.account_dir, grok_home, os.environ
                    ),
                    cwd=str(work_dir),
                    timeout_seconds=completion.timeout_seconds,
                )
            except subprocess.TimeoutExpired as e:
                raise ProviderTimeoutError(
                    f"grok -p did not answer within {e.timeout:g}s"
                ) from e
            except OSError as e:
                raise ProviderCallError(f"could not start grok: {e}") from e
        if finished.returncode != 0:
            detail = (
                finished.stderr.strip()[-_DETAIL_CHARS:]
                or finished.stdout.strip()[-_DETAIL_CHARS:]
                or "no output"
            )
            raise provider_call_error(
                f"grok -p exited {finished.returncode}: {detail}",
                classify_grok_failure(finish_reason="", error_details=detail),
            )
        return parse_grok_print_result(finished.stdout)
