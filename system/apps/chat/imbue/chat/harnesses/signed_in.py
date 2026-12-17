"""Deciding whether an account folder actually holds a working sign-in.

Used at exactly one moment: just after a sign-in flow finishes, to decide whether to commit
an account row. It is NOT a liveness check -- nothing polls this, and an account that stops
working later is discovered when a turn fails, not by asking here.

The three-way answer matters. Collapsing "could not run the probe" into "signed out" would
delete a folder the user just completed a browser OAuth into, because the probes shell out to
CLIs that fetch over the network and a 20-second hiccup is not evidence of anything.

One credential is not asked of a CLI at all. agy on a Gemini API key lists its models from its
own binary for any key, valid or not, and meets an invalid one at turn time by offering its
browser sign-in, which in a chat nobody is watching is a turn that never ends. So an account
holding a key is judged by asking the Gemini API whether it accepts that key: Google's, or the
endpoint the account names for its key.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any
from typing import Final

import httpx
from ai_integration.harnesses.antigravity.runner import read_agy_gemini_api_key
from ai_integration.harnesses.antigravity.runner import read_agy_gemini_base_url
from loguru import logger as _loguru_logger

from imbue.chat.harnesses.claude.auth import MANAGED_AUTH_ENV_KEYS
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.registry import build_account_binding
from imbue.concurrency_group.errors import ProcessError
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version

logger = _loguru_logger

_PROBE_TIMEOUT_SECONDS: Final = 30.0


class SignedIn(StrEnum):
    YES = "yes"
    NO = "no"
    # The probe could not answer. Keep the folder and let the user retry.
    UNKNOWN = "unknown"


# The command that answers, per harness, and the text that means "signed out" when the exit
# code alone cannot say.
_PROBES: Final[dict[HarnessType, tuple[tuple[str, ...], str | None]]] = {
    HarnessType.CLAUDE: (("claude", "auth", "status", "--json"), None),
    HarnessType.CODEX: (("codex", "login", "status"), None),
    # `agy models` fetches the catalogue over the network, so a non-zero exit means "signed
    # out OR the network blinked". Its text distinguishes the two, and the extra "Error"
    # guard keeps a transient failure from reading as a successful sign-in.
    HarnessType.ANTIGRAVITY: (("agy", "models"), "Please sign in"),
    # `grok whoami` exits 0 either way and prints "Not logged in" for a folder with no usable login.
    HarnessType.GROK: (("grok", "whoami"), "Not logged in"),
    # pi's lanes are file writes, so this is not asking "did a browser flow finish" -- it is
    # asking whether pi actually ACCEPTED the file we just wrote.
    #
    # The string matters: measured against 0.83.0, 0.84.1 and 0.87.1, an empty dir, an unknown
    # provider id and a malformed auth.json all print "No models available. Use /login ..."
    # and exit 0. Matching anything else -- "No usable API key is configured", which pi
    # prints when asked to take a TURN, not when asked to list -- makes NO unreachable and
    # the probe a network round trip that always says yes.
    HarnessType.PI_CODING: (("pi", "--list-models"), "No models available"),
}


# The Gemini API's list-models endpoint, which authenticates on the key header alone: no project,
# no billing context, no body. A key Google accepts answers 200; one it does not answers 400 with
# API_KEY_INVALID. A proxy in front of the API may not serve the listing at all, which is no
# verdict on the key.
_GEMINI_API_ORIGIN: Final = "https://generativelanguage.googleapis.com"
_GEMINI_MODELS_PATH: Final = "/v1beta/models"
_GEMINI_API_KEY_HEADER: Final = "x-goog-api-key"
# The statuses that are a verdict on the key. Any other (a rate limit, a 5xx, a captive portal's
# page) says nothing about it.
_GEMINI_KEY_REJECTED_STATUSES: Final = frozenset((400, 401, 403))


def _gemini_key_verdict(api_key: str, base_url: str | None, http_get: Callable[..., httpx.Response]) -> SignedIn:
    """Whether the Gemini API at ``base_url``, or Google's when there is none, accepts ``api_key``."""
    origin = base_url or _GEMINI_API_ORIGIN
    try:
        response = http_get(
            origin + _GEMINI_MODELS_PATH, headers={_GEMINI_API_KEY_HEADER: api_key}, timeout=_PROBE_TIMEOUT_SECONDS
        )
    except httpx.HTTPError as e:
        logger.warning("The Gemini API key check could not reach {}: {}", origin, e)
        return SignedIn.UNKNOWN
    if response.status_code == httpx.codes.OK:
        return SignedIn.YES
    if response.status_code in _GEMINI_KEY_REJECTED_STATUSES:
        return SignedIn.NO
    logger.warning("The Gemini API key check answered {}, which says nothing about the key", response.status_code)
    return SignedIn.UNKNOWN


def is_signed_in(
    harness: HarnessType,
    account_dir: Path,
    runner: Callable[..., Any] = run_local_command_modern_version,
    http_get: Callable[..., httpx.Response] = httpx.get,
) -> SignedIn:
    """Ask the harness's own CLI, or for a Gemini API key the Gemini API, whether this account folder is authenticated.

    `runner` and `http_get` are injectable so the decision table can be exercised without four
    CLIs on PATH and without a network round trip -- every arm below is a judgement about a
    command's output or a response's status, not about the command or the request.
    """
    if harness is HarnessType.ANTIGRAVITY:
        # None for an account holding a Google sign-in, which outranks a key and is agy's to judge.
        gemini_api_key = read_agy_gemini_api_key(account_dir)
        if gemini_api_key is not None:
            return _gemini_key_verdict(
                gemini_api_key.get_secret_value(), read_agy_gemini_base_url(account_dir), http_get
            )
    probe = _PROBES.get(harness)
    if probe is None:
        # Nothing to ask. A file write either happened or raised.
        return SignedIn.YES
    command, unauthenticated_text = probe

    # The scoping variable is layered OVER the ambient environment, never used alone:
    # `Popen` replaces rather than merges, so a bare {"CODEX_HOME": ...} would drop PATH and
    # the probe would fail closed on every account. A harness drops the ambient variables its CLI
    # would read in place of the account's (``AccountBinding.process_env``).
    #
    # But the ambient environment is the SERVER's, and on a workspace upgraded from the
    # shared-login era it can still carry ANTHROPIC_API_KEY. claude reports `loggedIn: true,
    # apiKeySource: ANTHROPIC_API_KEY` on the strength of that alone -- so an empty account
    # folder would commit as signed in, become the most-recently-used, and launch every later
    # chat with no credential. The question is whether THIS FOLDER is authenticated.
    process_env = build_account_binding(harness).process_env(account_dir)
    env = {name: value for name, value in process_env.items() if name not in MANAGED_AUTH_ENV_KEYS}
    try:
        finished = runner(
            command=list(command),
            is_checked=False,
            timeout=_PROBE_TIMEOUT_SECONDS,
            cwd=None,
            env=env,
            name=f"{harness.value} signed-in probe",
        )
    except ProcessError as e:
        logger.warning("{} signed-in probe could not run: {}", harness.value, e)
        return SignedIn.UNKNOWN
    if finished.is_timed_out:
        logger.warning("{} signed-in probe timed out", harness.value)
        return SignedIn.UNKNOWN

    output = (finished.stdout or "") + (finished.stderr or "")
    if unauthenticated_text is not None:
        if unauthenticated_text in output:
            return SignedIn.NO
        # A failure that is not the signed-out message is the network, not the credential.
        if "Error" in output or finished.returncode != 0:
            return SignedIn.UNKNOWN
        return SignedIn.YES
    return SignedIn.YES if finished.returncode == 0 else SignedIn.NO
