"""One sandbox's session and its sign-in, as the service's routes drive them.

A sandbox serves one sign-in: a session is installed, a sign-in is started and followed, and once it has succeeded
its result is read. The sign-in runs as a program of its own, in a process group of its own, so that it can be
ended with the browser it launched while the service goes on answering. The service holds how the sign-in stands in
memory and learns that the program ended when it is next asked, from the outcome file the program wrote.

A sign-in in the owner's own browser launches no browser. Its latchkey hands the authorization address to a
stand-in for ``xdg-open``, which leaves it in a file this module reads, and waits for the callback on loopback,
where this module repeats the one the web client carries here.
"""

import json
import os
import signal
import subprocess
import threading
from collections.abc import Mapping, Sequence
from typing import Final

import psutil
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from loguru import logger
from pydantic import Field, PrivateAttr

from auth_sandbox.callback import (
    CALLBACK_DELIVERY_TIMEOUT_SECONDS,
    carries_state,
    deliver_to_loopback,
    loopback_port_of_state,
    state_of_authorization_url,
)
from auth_sandbox.errors import AuthSandboxError
from auth_sandbox.runtime_files import SandboxPaths, write_private_file
from auth_sandbox.session import (
    SessionMaterial,
    install_session,
    is_session_installed,
)
from auth_sandbox.sign_in import SignInBrowser, SignInRequest, read_outcome
from auth_sandbox.sign_in_program import (
    ACCOUNT_OPTION,
    FRESH_OPTION,
    METHOD_OPTION,
    OUTCOME_FILE_OPTION,
    OWN_BROWSER_OPTION,
    REGISTRATION_FILE_OPTION,
    RUNTIME_DIR_OPTION,
)

# The sign-in is a program of its own because it waits on a person for as long as they take, and cancelling one
# has to end it with the browser it launched.
SIGN_IN_COMMAND_NAME: Final[str] = "auth-sandbox-sign-in"
# How long an ended sign-in gets to close its browser before what is left of it is killed.
SIGN_IN_STOP_GRACE_SECONDS: Final[float] = 3.0


class SignInState(UpperCaseStrEnum):
    """How a sandbox's sign-in stands."""

    IDLE = "IDLE"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class SessionRefusalCode(UpperCaseStrEnum):
    """Why the sandbox's state refuses a request."""

    NO_SESSION = "NO_SESSION"
    SIGN_IN_RUNNING = "SIGN_IN_RUNNING"
    SIGNED_IN = "SIGNED_IN"
    NOT_SIGNED_IN = "NOT_SIGNED_IN"
    CALLBACK_NOT_EXPECTED = "CALLBACK_NOT_EXPECTED"


class SessionRefusedError(AuthSandboxError):
    """The sandbox's state does not allow what was asked of it."""

    def __init__(self, code: SessionRefusalCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class SignInResultMissingError(AuthSandboxError, FileNotFoundError):
    """A sign-in succeeded but the store it wrote is not where latchkey keeps one."""


class SignInStatus(FrozenModel):
    """How the sign-in stands, as the service answers it."""

    state: SignInState = Field(description="Where the sign-in is")
    account: str | None = Field(
        description="The one account the sign-in stored, once it has succeeded"
    )
    detail: str | None = Field(description="Why the sign-in failed, when it did")
    browser: SignInBrowser = Field(
        description="The browser of the sign-in that was last started; the sandbox's before any was"
    )
    authorization_url: str | None = Field(
        description=(
            "The address the owner opens in their own browser, once latchkey has opened it; None for a sign-in in"
            " the sandbox's browser"
        )
    )


class SignInResult(FrozenModel):
    """What a sign-in that succeeded left in the sandbox's store, as the store holds it under the session's key."""

    account: str = Field(description="The one account the sign-in stored")
    store: bytes = Field(description="The store's credentials.json.enc")
    data_format_version: bytes = Field(description="The store's data-format-version")


def _terminate_process_tree(
    process: subprocess.Popen[bytes], grace_seconds: float
) -> None:
    """End a sign-in program, its process group, and everything it started.

    Playwright starts the browser in a process group of its own, so the program's group alone would leave the
    browser running: every descendant is signalled itself as well. Each gets a SIGTERM and ``grace_seconds`` to close,
    and what is left then is killed.
    """
    try:
        leader = psutil.Process(process.pid)
        processes = [leader, *leader.children(recursive=True)]
    except psutil.NoSuchProcess:
        processes = []
    _signal_group(process.pid, signal.SIGTERM)
    for descendant in processes:
        try:
            descendant.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(processes, timeout=grace_seconds)
    for survivor in alive:
        try:
            survivor.kill()
        except psutil.NoSuchProcess:
            pass
    _signal_group(process.pid, signal.SIGKILL)
    process.wait()


def _signal_group(group_id: int, signal_number: signal.Signals) -> None:
    try:
        os.killpg(group_id, signal_number)
    except ProcessLookupError:
        pass


def _callback_not_expected() -> SessionRefusedError:
    return SessionRefusedError(
        SessionRefusalCode.CALLBACK_NOT_EXPECTED,
        "No sign-in in the owner's own browser is waiting for this callback.",
    )


class SandboxSession(MutableModel):
    """The sandbox's session and its sign-in: what every route but the health one reads or changes."""

    paths: SandboxPaths = Field(frozen=True, description="The sandbox's runtime files")
    sign_in_command: tuple[str, ...] = Field(
        frozen=True,
        description="The sign-in program's command line, before the arguments of one sign-in",
    )
    base_environment: Mapping[str, str] = Field(
        frozen=True, description="The environment a sign-in program starts with"
    )
    stop_grace_seconds: float = Field(
        default=SIGN_IN_STOP_GRACE_SECONDS,
        frozen=True,
        description="How long an ended sign-in gets to close its browser",
    )
    callback_timeout_seconds: float = Field(
        default=CALLBACK_DELIVERY_TIMEOUT_SECONDS,
        frozen=True,
        description="How long latchkey's loopback server gets to answer a callback",
    )

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _state: SignInState = PrivateAttr(default=SignInState.IDLE)
    _account: str | None = PrivateAttr(default=None)
    _detail: str | None = PrivateAttr(default=None)
    _is_new_account: bool = PrivateAttr(default=False)
    _browser: SignInBrowser = PrivateAttr(default=SignInBrowser.SANDBOX)
    _process: subprocess.Popen[bytes] | None = PrivateAttr(default=None)

    def install(self, material: SessionMaterial) -> None:
        """Install a session, replacing the one before it.

        Raises:
            SessionRefusedError: while a sign-in runs, and once one has succeeded.
        """
        with self._lock:
            self._refresh_locked()
            self._refuse_while_running_or_signed_in_locked()
            install_session(material, self.paths)

    def start_sign_in(self, request: SignInRequest) -> None:
        """Start the sign-in program for one sign-in. A program that cannot be started is a sign-in that failed.

        Raises:
            SessionRefusedError: with no session installed, while a sign-in runs, and once one has succeeded.
        """
        with self._lock:
            self._refresh_locked()
            self._refuse_while_running_or_signed_in_locked()
            if not is_session_installed(self.paths):
                raise SessionRefusedError(
                    SessionRefusalCode.NO_SESSION,
                    "No session is installed in this sandbox.",
                )
            self._account = None
            self._detail = None
            self._is_new_account = request.is_new_account
            self._browser = request.browser
            self.paths.sign_in_outcome_path.unlink(missing_ok=True)
            # Before any sign-in, so a second attempt never answers the address of the first.
            self.paths.authorization_url_path.unlink(missing_ok=True)
            try:
                self._process = subprocess.Popen(
                    self._prepare_sign_in_locked(request),
                    env=dict(self.base_environment),
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as e:
                logger.error("The sign-in program could not be started: {}", e)
                self._state = SignInState.FAILED
                self._detail = "The sandbox could not start the sign-in."
                return
            self._state = SignInState.RUNNING

    def sign_in_status(self) -> SignInStatus:
        with self._lock:
            self._refresh_locked()
            return SignInStatus(
                state=self._state,
                account=self._account,
                detail=self._detail,
                browser=self._browser,
                authorization_url=self._authorization_url_locked(),
            )

    def deliver_callback(self, parameters: Sequence[tuple[str, str]]) -> None:
        """Hand latchkey the callback of the sign-in that runs in the owner's own browser.

        The callback goes to the loopback port named by the ``state`` of the authorization address the sandbox
        recorded, and only when it carries that ``state`` itself. How the sign-in then ended is read from its
        status, as for any sign-in.

        Raises:
            SessionRefusedError: unless such a sign-in is running, has an authorization address, and its latchkey
                answers; a second delivery of the same callback finds none of that.
        """
        with self._lock:
            self._refresh_locked()
            authorization_url = self._authorization_url_locked()
            if self._state != SignInState.RUNNING or authorization_url is None:
                raise _callback_not_expected()
            expected_state = state_of_authorization_url(authorization_url)
            if expected_state is None or not carries_state(parameters, expected_state):
                raise _callback_not_expected()
            port = loopback_port_of_state(expected_state)
            if port is None:
                logger.error(
                    "The authorization address of the sign-in names no loopback port in its state"
                )
                raise _callback_not_expected()
        # Outside the lock: latchkey may take a while to answer, and how the sign-in stands is asked meanwhile.
        if not deliver_to_loopback(port, parameters, self.callback_timeout_seconds):
            raise _callback_not_expected()

    def cancel_sign_in(self) -> None:
        """End a running sign-in with the browser it launched. Anything else is left as it stands, so cancelling
        twice, or after the sign-in ended by itself, changes nothing."""
        with self._lock:
            self._refresh_locked()
            if self._state != SignInState.RUNNING or self._process is None:
                return
            _terminate_process_tree(self._process, self.stop_grace_seconds)
            self._process = None
            self._state = SignInState.CANCELLED
            self._detail = None

    def result(self) -> SignInResult:
        """The account a sign-in stored and the store that holds it.

        Raises:
            SessionRefusedError: before a sign-in has succeeded.
            SignInResultMissingError: when the store is not where the sign-in should have left it.
        """
        with self._lock:
            account = self._require_signed_in_locked()
            try:
                return SignInResult(
                    account=account,
                    store=self.paths.latchkey_credentials_store_path.read_bytes(),
                    data_format_version=self.paths.latchkey_data_format_version_path.read_bytes(),
                )
            except FileNotFoundError as e:
                raise SignInResultMissingError(
                    f"the sign-in left no {e.filename}"
                ) from e

    def browser_state(self) -> bytes | None:
        """The sandbox's browser state as the sign-in left it, or None when there is none or the sign-in was of a
        new account, whose browser knew only that account.

        Raises:
            SessionRefusedError: before a sign-in has succeeded.
        """
        with self._lock:
            self._require_signed_in_locked()
            if self._is_new_account:
                return None
            try:
                return self.paths.latchkey_browser_state_path.read_bytes()
            except FileNotFoundError:
                return None

    def shut_down(self) -> None:
        """End a sign-in that is still running, for when the service stops."""
        self.cancel_sign_in()

    def _prepare_sign_in_locked(self, request: SignInRequest) -> list[str]:
        """The sign-in program's command line for one sign-in, with the registration it names written where the
        program reads it."""
        argv = [
            *self.sign_in_command,
            RUNTIME_DIR_OPTION,
            str(self.paths.runtime_dir),
            OUTCOME_FILE_OPTION,
            str(self.paths.sign_in_outcome_path),
        ]
        if request.registration is None:
            self.paths.sign_in_registration_path.unlink(missing_ok=True)
        else:
            write_private_file(
                self.paths.sign_in_registration_path,
                json.dumps(request.registration).encode("utf-8"),
            )
            argv.extend(
                [REGISTRATION_FILE_OPTION, str(self.paths.sign_in_registration_path)]
            )
        if request.account is not None:
            argv.append(f"{ACCOUNT_OPTION}={request.account}")
        if request.is_new_account:
            argv.append(FRESH_OPTION)
        if request.method is not None:
            argv.append(f"{METHOD_OPTION}={request.method.value}")
        if request.browser == SignInBrowser.OWN:
            argv.append(OWN_BROWSER_OPTION)
        argv.extend(["--", request.service])
        return argv

    def _authorization_url_locked(self) -> str | None:
        """The address latchkey opened for a sign-in in the owner's own browser, as the stand-in for ``xdg-open``
        left it; None for a sign-in in the sandbox's browser, and until latchkey has opened one."""
        if self._browser != SignInBrowser.OWN:
            return None
        try:
            authorization_url = self.paths.authorization_url_path.read_text(
                encoding="utf-8"
            ).strip()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            logger.error(
                "The sign-in's authorization address at {} cannot be read: {}",
                self.paths.authorization_url_path,
                type(e).__name__,
            )
            return None
        return authorization_url or None

    def _refuse_while_running_or_signed_in_locked(self) -> None:
        if self._state == SignInState.RUNNING:
            raise SessionRefusedError(
                SessionRefusalCode.SIGN_IN_RUNNING, "A sign-in is running."
            )
        if self._state == SignInState.SUCCEEDED:
            raise SessionRefusedError(
                SessionRefusalCode.SIGNED_IN,
                "This sandbox's sign-in has succeeded.",
            )

    def _require_signed_in_locked(self) -> str:
        self._refresh_locked()
        if self._state != SignInState.SUCCEEDED or self._account is None:
            raise SessionRefusedError(
                SessionRefusalCode.NOT_SIGNED_IN, "No sign-in has succeeded."
            )
        return self._account

    def _refresh_locked(self) -> None:
        """Take in the end of the sign-in program, if it has ended since this was last asked."""
        if self._state != SignInState.RUNNING or self._process is None:
            return
        returncode = self._process.poll()
        if returncode is None:
            return
        self._process = None
        outcome = read_outcome(self.paths.sign_in_outcome_path)
        if outcome is None:
            self._state = SignInState.FAILED
            self._detail = (
                f"The sign-in ended without saying how (it exited {returncode})."
            )
        elif outcome.is_signed_in and outcome.account is not None:
            self._state = SignInState.SUCCEEDED
            self._account = outcome.account
        else:
            self._state = SignInState.FAILED
            self._detail = outcome.detail
