"""The models a grok ACCOUNT offers, asked of the account itself rather than of one of its agents.

`grok models` run with the account folder as grok's home fetches the account's model list and leaves it in that home's
model cache (``MODELS_CACHE_RELATIVE_PATH``), which is what the switch dialog reads for an account the chat is not on
yet. The command starts no daemon and takes about a second.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final

from imbue.chat.harnesses.grok.account_binding import GrokAccountBinding
from imbue.concurrency_group.errors import ProcessError
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version

# grok's copy of the model list its sign-in was last offered, under a grok home.
MODELS_CACHE_RELATIVE_PATH: Final[Path] = Path("agent-host", "models_cache.json")

_MODELS_COMMAND: Final[tuple[str, ...]] = ("grok", "models")
_PROBE_TIMEOUT_SECONDS: Final[float] = 30.0


class GrokAccountProbeError(RuntimeError):
    """`grok models` did not run to completion on the account folder."""


def refresh_grok_account_models(
    account_dir: Path, runner: Callable[..., Any] = run_local_command_modern_version
) -> None:
    """Run `grok models` on ``account_dir``, which writes the account's model list to its model cache.

    Raises ``GrokAccountProbeError`` when grok could not run, timed out or failed. A grok with no usable sign-in exits
    cleanly and writes no list.
    """
    try:
        finished = runner(
            command=list(_MODELS_COMMAND),
            is_checked=False,
            timeout=_PROBE_TIMEOUT_SECONDS,
            cwd=None,
            env=GrokAccountBinding().process_env(account_dir),
            name="grok account models probe",
        )
    except ProcessError as e:
        raise GrokAccountProbeError(f"grok models could not run: {e}") from e
    if finished.is_timed_out:
        raise GrokAccountProbeError(f"grok models did not finish within {_PROBE_TIMEOUT_SECONDS:.0f}s")
    if finished.returncode != 0:
        raise GrokAccountProbeError(f"grok models exited {finished.returncode}: {finished.stderr.strip()[-300:]}")
