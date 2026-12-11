"""The sign-in program: one browser sign-in, run as a process of its own that the sandbox's service starts and can
end.

``auth-sandbox-sign-in <service> [--account A] [--fresh] [--method M] [--own-browser] [--registration-file PATH]
--outcome-file PATH`` reads the session the service installed (the key and the fingerprint settings under the
runtime directory), signs in, and writes how it ended to the outcome file as its last act. The service decides from
that file, not from what the program prints: a program that ends without one has failed.

With ``--own-browser`` the owner logs in in the browser their web client runs in. The program then puts the
stand-in for ``xdg-open`` first on its own ``PATH`` and names the file the stand-in writes, so that the latchkey it
starts leaves the authorization address where the service reads it, and hands latchkey the payload the sandbox was
created with (``AUTH_SANDBOX_CALLBACK_PAYLOAD``).

Exit codes: 0 when the sign-in succeeded; 1 when it failed (latchkey's reason is the outcome's detail); 3 when the
sandbox itself could not run it (a missing key or settings, no ``latchkey`` binary, a config or a directory that
cannot be read or written). Nothing here prints a key, and no key is ever in an argument.
"""

import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import click
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr_latchkey.core import LatchkeyError
from loguru import logger
from pydantic import Field, JsonValue

from auth_sandbox.environment import (
    callback_payload_from_environ,
    own_browser_sign_in_environment,
    sandbox_identity,
    sign_in_environment,
)
from auth_sandbox.errors import (
    MissingMaterialError,
    ServiceConfigurationError,
    SessionError,
    SignInRequestError,
)
from auth_sandbox.interfaces import (
    BrowserWindowInterface,
    ClockInterface,
    LatchkeyRunnerInterface,
    SignInLatchkeyInterface,
)
from auth_sandbox.page_focus import start_giving_page_the_keyboard
from auth_sandbox.primitives import (
    DEFAULT_LATCHKEY_BINARY,
    LATCHKEY_BINARY_ENV_VAR,
    RUNTIME_DIR,
    SHIMS_DIR,
    XDG_OPEN_SHIM_NAME,
)
from auth_sandbox.runtime_files import SandboxPaths, read_key
from auth_sandbox.session import read_session_settings
from auth_sandbox.sign_in import (
    SignInBrowser,
    SignInOutcome,
    SignInRequest,
    offered_sign_in_browsers,
    parse_sign_in_request,
    run_sign_in,
    write_outcome,
)

EXIT_SIGNED_IN: Final[int] = 0
EXIT_FAILED: Final[int] = 1
EXIT_MISSING_MATERIAL: Final[int] = 3

ACCOUNT_OPTION: Final[str] = "--account"
FRESH_OPTION: Final[str] = "--fresh"
METHOD_OPTION: Final[str] = "--method"
OWN_BROWSER_OPTION: Final[str] = "--own-browser"
SHIMS_DIR_OPTION: Final[str] = "--shims-dir"
REGISTRATION_FILE_OPTION: Final[str] = "--registration-file"
OUTCOME_FILE_OPTION: Final[str] = "--outcome-file"
RUNTIME_DIR_OPTION: Final[str] = "--runtime-dir"


class SignInDependencies(FrozenModel):
    """What a sign-in runs latchkey through."""

    latchkey: SignInLatchkeyInterface = Field(
        description="Latchkey's sign-in flow over the sandbox's directory"
    )
    runner: LatchkeyRunnerInterface = Field(
        description="What runs latchkey's read-only queries"
    )
    environment: Mapping[str, str] = Field(
        description="The environment the queries run under"
    )
    browser_window: BrowserWindowInterface = Field(
        description="The browser's window on the display, whose keyboard is moved into the page once it is there"
    )
    clock: ClockInterface = Field(description="The clock that wait runs on")


# Builds the dependencies from the sandbox's paths, the ``latchkey`` to run, and the sign-in's environment.
SignInDependenciesBuilder = Callable[
    [SandboxPaths, str, Mapping[str, str]], SignInDependencies
]


def _read_registration(path: Path | None) -> dict[str, JsonValue] | None:
    if path is None:
        return None
    try:
        registration = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise MissingMaterialError(f"no registration at {path}") from e
    except json.JSONDecodeError as e:
        raise SignInRequestError(
            f"the registration at {path} is not valid JSON: {e.msg}"
        ) from e
    if not isinstance(registration, dict):
        raise SignInRequestError(f"the registration at {path} is not a JSON object")
    return registration


def _sign_in(
    request: SignInRequest,
    paths: SandboxPaths,
    latchkey_binary: str,
    shims_dir: Path,
    callback_payload: str | None,
    build_dependencies: SignInDependenciesBuilder,
) -> SignInOutcome:
    key = read_key(paths.latchkey_key_path)
    settings = read_session_settings(paths.session_settings_path)
    paths.latchkey_directory.mkdir(parents=True, exist_ok=True)
    environment = sign_in_environment(
        os.environ,
        sandbox_identity(os.environ, settings),
        paths.latchkey_directory,
        key,
    )
    is_own_browser = request.browser == SignInBrowser.OWN
    if is_own_browser:
        # Without the stand-in latchkey would open the address with whatever ``xdg-open`` the image has, on the
        # Screen, and the service would never learn it.
        if not (shims_dir / XDG_OPEN_SHIM_NAME).is_file():
            raise MissingMaterialError(
                f"no stand-in for {XDG_OPEN_SHIM_NAME} in {shims_dir}"
            )
        environment = own_browser_sign_in_environment(
            environment, shims_dir, paths.authorization_url_path
        )
    dependencies = build_dependencies(paths, latchkey_binary, environment)
    if not is_own_browser:
        # The sign-in blocks until the browser closes; the keyboard is moved into the page beside it, once the
        # window is there (``page_focus``).
        start_giving_page_the_keyboard(dependencies.browser_window, dependencies.clock)
    return run_sign_in(
        request,
        dependencies.latchkey,
        dependencies.runner,
        latchkey_binary,
        dependencies.environment,
        paths.latchkey_browser_state_path,
        callback_payload,
    )


def build_sign_in_command(
    build_dependencies: SignInDependenciesBuilder,
) -> click.Command:
    """The sign-in program over the given latchkey: its arguments, its outcome file and its exit codes are the same
    whatever runs latchkey, so a stand-in for latchkey is driven exactly as the real one is."""

    @click.command()
    @click.argument("service")
    @click.option(
        ACCOUNT_OPTION,
        default=None,
        help=(
            "The account the owner picked; named to latchkey only for a service that cannot tell who logged in (a "
            "service that can stores under the account it detects and refuses one the sandbox's fresh store lacks)."
        ),
    )
    @click.option(
        FRESH_OPTION,
        "is_fresh",
        is_flag=True,
        help=(
            "Start the browser without the machine's session (adding a new account): the browser state the "
            "session installed is removed first."
        ),
    )
    @click.option(
        METHOD_OPTION,
        default=None,
        help=(
            "A way to sign in to SERVICE that it has beside its own sign-in (APP authorizes the app Imbue provides "
            "for it, which github has), run in place of the service's own."
        ),
    )
    @click.option(
        OWN_BROWSER_OPTION,
        "is_own_browser",
        is_flag=True,
        help=(
            "Sign in in the owner's own browser: latchkey opens no browser here, the stand-in for xdg-open leaves "
            "the authorization address under the runtime directory, and the service hands latchkey the callback."
        ),
    )
    @click.option(
        SHIMS_DIR_OPTION,
        type=click.Path(path_type=Path),
        default=SHIMS_DIR,
        show_default=True,
        help=f"The directory of the stand-in for xdg-open, put first on PATH for {OWN_BROWSER_OPTION}.",
    )
    @click.option(
        REGISTRATION_FILE_OPTION,
        type=click.Path(path_type=Path),
        default=None,
        help="How the machine's catalog describes SERVICE, as JSON, for a service the machine registered itself.",
    )
    @click.option(
        OUTCOME_FILE_OPTION,
        type=click.Path(path_type=Path),
        required=True,
        help="Where to write how the sign-in ended.",
    )
    @click.option(
        RUNTIME_DIR_OPTION,
        type=click.Path(path_type=Path),
        default=RUNTIME_DIR,
        show_default=True,
        help="The sandbox's tmpfs: the session's key and settings and the latchkey directory.",
    )
    @click.option(
        "--latchkey-binary",
        default=lambda: os.environ.get(
            LATCHKEY_BINARY_ENV_VAR, DEFAULT_LATCHKEY_BINARY
        ),
        help=f"The latchkey CLI to run (default: ${LATCHKEY_BINARY_ENV_VAR}, else the one on PATH).",
    )
    def sign_in_command(
        service: str,
        account: str | None,
        is_fresh: bool,
        method: str | None,
        is_own_browser: bool,
        shims_dir: Path,
        registration_file: Path | None,
        outcome_file: Path,
        runtime_dir: Path,
        latchkey_binary: str,
    ) -> None:
        """Run latchkey's browser sign-in for SERVICE, on the Screen or in the owner's own browser, storing the
        credential in the sandbox, and write how it ended to the outcome file."""
        logger.remove()
        logger.add(sys.stderr, level="ERROR")
        paths = SandboxPaths(runtime_dir=runtime_dir)
        try:
            callback_payload = callback_payload_from_environ(os.environ)
            request = parse_sign_in_request(
                {
                    "service": service,
                    "account": account,
                    "is_new_account": is_fresh,
                    "registration": _read_registration(registration_file),
                    "method": method,
                    "browser": SignInBrowser.OWN.value if is_own_browser else None,
                },
                offered_sign_in_browsers(callback_payload),
            )
            outcome = _sign_in(
                request,
                paths,
                latchkey_binary,
                shims_dir,
                callback_payload,
                build_dependencies,
            )
            exit_code = EXIT_SIGNED_IN if outcome.is_signed_in else EXIT_FAILED
        except (
            MissingMaterialError,
            ServiceConfigurationError,
            SessionError,
            SignInRequestError,
            LatchkeyError,
            OSError,
        ) as e:
            outcome = SignInOutcome(
                is_signed_in=False,
                account=None,
                detail=f"The sandbox could not run the sign-in: {e}",
            )
            exit_code = EXIT_MISSING_MATERIAL
        if outcome.detail is not None:
            click.echo(outcome.detail, err=True)
        write_outcome(outcome_file, outcome)
        sys.exit(exit_code)

    return sign_in_command
