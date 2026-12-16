"""The models a codex ACCOUNT offers, asked of the account itself rather than of one of its agents.

Codex's picker is DYNAMIC: the model set, each model's efforts, and its fast support are all
account-derived (subscription tier), so -- unlike a static catalog -- there is nothing to offer for
an account until a codex signed in AS that account has been asked. The switch dialog needs exactly
that for an account the chat is not on yet: a rebind's destination, or a handoff's.

So the account is asked directly, through ai_integration's probe of a ``codex app-server`` whose
``CODEX_HOME`` is the account folder. The two accounts of one provider genuinely differ (one offered a
model and a service tier the other did not), which is why an agent of a DIFFERENT account is not an
acceptable stand-in.

Other questions for the account's own codex (its connected apps) go through ``ask_codex_account``: a
daemon spawned into a ConcurrencyGroup owned by the call and torn down before it returns.
"""

import os
import time
from collections.abc import Callable
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from typing import TypeVar

from ai_integration.codex_models import CodexModelProbeError
from ai_integration.codex_models import probe_codex_model_entries
from loguru import logger as _loguru_logger
from pydantic import ValidationError

from imbue.chat.harnesses.codex.account_binding import CodexAccountBinding
from imbue.concurrency_group.concurrency_group import ConcurrencyExceptionGroup
from imbue.concurrency_group.concurrency_group import ConcurrencyGroup
from imbue.concurrency_group.errors import ConcurrencyGroupError
from imbue.concurrency_group.local_process import RunningProcess
from imbue.mngr_codex.app_server_client import CodexAppServerClient
from imbue.mngr_codex.app_server_client import CodexAppServerError
from imbue.mngr_codex.app_server_client import CodexModel
from imbue.mngr_codex.app_server_client import connect_app_server_transport

logger = _loguru_logger

_PROBE_CLIENT_NAME: Final[str] = "minds-chat-account-models"
_PROBE_CLIENT_VERSION: Final[str] = "1"
# The daemon binds its socket in well under a second; the ceiling is for a loaded host.
_SOCKET_WAIT_SECONDS: Final[float] = 15.0
_SOCKET_POLL_INTERVAL_SECONDS: Final[float] = 0.05
# A ceiling on the whole probe, so a wedged daemon cannot hold the dialog's request open.
_PROBE_TIMEOUT_SECONDS: Final[float] = 30.0
# Layered over the server's own environment, never used alone: the child needs PATH to find codex.
# But the server's environment is not neutral -- a workspace can carry an ambient OPENAI_API_KEY,
# and a codex that reads one answers for THAT key rather than for the folder we are asking about,
# which is the one thing this probe must never do. Same reasoning as the signed-in probe's.
_AMBIENT_AUTH_KEYS: Final[frozenset[str]] = frozenset(("OPENAI_API_KEY",))


class AccountModelProbeError(RuntimeError):
    """The account's own codex could not be asked (for its models, or anything else): it would not start, bind, or answer."""


_AnswerT = TypeVar("_AnswerT")


def codex_account_environment(account_dir: Path) -> dict[str, str]:
    """The server's environment with codex bound to ``account_dir`` and no ambient key to answer for instead."""
    environment = {key: value for key, value in os.environ.items() if key not in _AMBIENT_AUTH_KEYS}
    environment.update(CodexAccountBinding().account_env(account_dir))
    return environment


def _wait_for_socket(socket_path: Path, process: RunningProcess, deadline: float) -> None:
    """Block until the daemon has bound ``socket_path``, or raise when it dies without binding.

    Polled rather than awaited: codex prints nothing when it binds (verified against 0.154.0 --
    its only startup line is an unrelated sandbox warning), so there is no readiness signal to
    block on. mngr's own launcher waits the same way.

    The child is watched alongside the socket because a codex that starts and exits -- signed out,
    crashed, a build with no ``app-server`` -- is the common failure, and waiting the full ceiling
    out on it would hold the switch dialog's request open for fifteen seconds and then report a
    bind timeout, hiding the reason codex itself printed.
    """
    while time.monotonic() < deadline:
        if socket_path.exists():
            return
        if process.is_finished():
            stderr = process.read_stderr().strip() or "no output"
            raise AccountModelProbeError(
                f"codex app-server exited (code {process.returncode}) without binding {socket_path}: {stderr}"
            )
        time.sleep(_SOCKET_POLL_INTERVAL_SECONDS)
    raise AccountModelProbeError(f"codex app-server did not bind {socket_path} within {_SOCKET_WAIT_SECONDS:.0f}s")


def probe_codex_account_models(account_dir: Path) -> tuple[CodexModel, ...]:
    """The raw ``model/list`` the account's own codex answers, or raise :class:`AccountModelProbeError`.

    Raw entries, not mapped options: the caller persists exactly what the daemon said, so a later
    change to the mapping needs no second probe.
    """
    try:
        entries = probe_codex_model_entries(account_dir)
        return tuple(CodexModel.model_validate(entry) for entry in entries)
    except (CodexModelProbeError, ValidationError) as e:
        raise AccountModelProbeError(f"could not ask the codex account at {account_dir} for its models: {e}") from e


def _remove_socket(socket_path: Path) -> None:
    """Drop the account's socket path, warning rather than raising when it will not go.

    Best effort at both ends of a probe: a socket a killed probe left behind is otherwise taken for
    a live daemon, and one this probe bound would otherwise outlive it. Neither is worth failing the
    caller over, and raising here would escape the translation below -- an ``OSError`` from the
    removal is not an answer about the account's models, and the picker's sidecar fallback (which
    only catches :class:`AccountModelProbeError`) would be skipped for it.
    """
    try:
        socket_path.unlink(missing_ok=True)
    except OSError as e:
        logger.warning("Could not remove the codex account probe socket {}: {}", socket_path, e)


def ask_codex_account(
    account_dir: Path,
    socket_path: Path,
    ask: Callable[[CodexAppServerClient], _AnswerT],
    config_overrides: Sequence[str] = (),
    timeout_seconds: float = _PROBE_TIMEOUT_SECONDS,
) -> _AnswerT:
    """Launch a codex bound to ``account_dir`` on ``socket_path``, hand ``ask`` its initialized client, and tear it down.

    ``config_overrides`` are ``key=value`` settings for this one daemon, over the account folder's own config.
    Raises :class:`AccountModelProbeError`. Two daemons cannot share a socket path.
    """
    _remove_socket(socket_path)
    override_arguments = [argument for override in config_overrides for argument in ("-c", override)]
    command = ["codex", *override_arguments, "app-server", "--listen", f"unix://{socket_path}"]
    deadline = time.monotonic() + _SOCKET_WAIT_SECONDS
    try:
        with ConcurrencyGroup(name="codex-account-probe") as group:
            # Unchecked and explicitly terminated: the probe ends by killing a daemon that would
            # otherwise run forever, and SIGTERM is not a failure to report.
            process = group.run_process_in_background(
                command=command,
                env=codex_account_environment(account_dir),
                is_checked_by_group=False,
                timeout=timeout_seconds,
                name="codex account probe",
            )
            try:
                _wait_for_socket(socket_path, process, deadline)
                client = CodexAppServerClient(transport=connect_app_server_transport(socket_path))
                try:
                    client.initialize(_PROBE_CLIENT_NAME, _PROBE_CLIENT_VERSION)
                    return ask(client)
                finally:
                    client.close()
            finally:
                process.terminate()
    # Whatever fails inside the group reaches the caller only when the group exits, re-raised as
    # its ExceptionGroup rather than as itself -- including a missing codex, whose spawn failure
    # ``run_process_in_background`` raises right there in the body.
    except (CodexAppServerError, ConcurrencyExceptionGroup, ConcurrencyGroupError, OSError) as e:
        raise AccountModelProbeError(f"could not ask the codex account at {account_dir}: {e}") from e
    finally:
        _remove_socket(socket_path)
