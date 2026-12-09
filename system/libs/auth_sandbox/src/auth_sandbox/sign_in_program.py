"""The sign-in program: one browser sign-in, run as a process of its own that the sandbox's service starts and can
end.

``auth-sandbox-sign-in <service> [--account A] [--fresh] [--github-app] [--registration-file PATH] --outcome-file
PATH`` reads the session the service installed (the key and the fingerprint settings under the runtime directory),
signs in, and writes how it ended to the outcome file as its last act. The service decides from that file, not from
what the program prints: a program that ends without one has failed.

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

from auth_sandbox.environment import sandbox_identity, sign_in_environment
from auth_sandbox.errors import MissingMaterialError, SessionError, SignInRequestError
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
)
from auth_sandbox.runtime_files import SandboxPaths, read_key
from auth_sandbox.session import read_session_settings
from auth_sandbox.sign_in import (
    SignInOutcome,
    SignInRequest,
    parse_sign_in_request,
    run_sign_in,
    write_outcome,
)

EXIT_SIGNED_IN: Final[int] = 0
EXIT_FAILED: Final[int] = 1
EXIT_MISSING_MATERIAL: Final[int] = 3

ACCOUNT_OPTION: Final[str] = "--account"
FRESH_OPTION: Final[str] = "--fresh"
GITHUB_APP_OPTION: Final[str] = "--github-app"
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
    dependencies = build_dependencies(paths, latchkey_binary, environment)
    # The sign-in blocks until the browser closes; the keyboard is moved into the page beside it, once the window
    # is there (``page_focus``).
    start_giving_page_the_keyboard(dependencies.browser_window, dependencies.clock)
    return run_sign_in(
        request,
        dependencies.latchkey,
        dependencies.runner,
        latchkey_binary,
        dependencies.environment,
        paths.latchkey_browser_state_path,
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
        GITHUB_APP_OPTION,
        "is_github_app",
        is_flag=True,
        help=(
            "Sign in to GitHub by authorizing the GitHub app, in place of the personal access token latchkey "
            "otherwise creates."
        ),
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
        is_github_app: bool,
        registration_file: Path | None,
        outcome_file: Path,
        runtime_dir: Path,
        latchkey_binary: str,
    ) -> None:
        """Run latchkey's browser sign-in for SERVICE on the Screen, storing the credential in the sandbox, and
        write how it ended to the outcome file."""
        logger.remove()
        logger.add(sys.stderr, level="ERROR")
        paths = SandboxPaths(runtime_dir=runtime_dir)
        try:
            request = parse_sign_in_request(
                {
                    "service": service,
                    "account": account,
                    "is_new_account": is_fresh,
                    "registration": _read_registration(registration_file),
                    "is_github_app": is_github_app,
                }
            )
            outcome = _sign_in(request, paths, latchkey_binary, build_dependencies)
            exit_code = EXIT_SIGNED_IN if outcome.is_signed_in else EXIT_FAILED
        except (
            MissingMaterialError,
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
