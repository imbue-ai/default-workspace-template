"""The library's console scripts, each a thin entry point over the modules beside it: the sandbox's service, the
sign-in program the service starts, the claim watcher the boot script runs, and the image build's config renderer
and plugin installer.
"""

import os
import shutil
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

import click
from imbue.mngr_latchkey.core import Latchkey
from imbue.mngr_latchkey.service_plugins import (
    KNOWN_SERVICE_PLUGINS,
    fetch_plugin_archive,
)
from loguru import logger

from auth_sandbox.claim import CLAIM_POLL_INTERVAL_SECONDS, ClaimPaths, serve_claim
from auth_sandbox.errors import MissingMaterialError, ServiceConfigurationError
from auth_sandbox.image_plugins import build_install_plugins_command
from auth_sandbox.latchkey_adapter import (
    LatchkeyAdapter,
    SubprocessLatchkeyRunner,
    SystemClock,
)
from auth_sandbox.primitives import (
    CLAIM_PATH,
    HEALTH_ROUTE,
    INSTALL_DIR,
    LATCHKEY_GATEWAY_ENV_VAR,
    RUNTIME_DIR,
    SCREEN_SERVICE_URL,
    SERVICE_LOOPBACK_HOST,
    SERVICE_PORT,
    SIGN_IN_BROWSER_PATH,
    VENV_DIRNAME,
)
from auth_sandbox.runtime_files import SandboxPaths
from auth_sandbox.screen_browser import LatchkeyScreenBrowser
from auth_sandbox.screen_probe import HttpScreenProbe
from auth_sandbox.service import (
    ServiceSettings,
    build_app,
    chrome_origin_from_environ,
)
from auth_sandbox.serving import serve_in_background, wait_for_shutdown_signal
from auth_sandbox.sign_in_program import (
    EXIT_MISSING_MATERIAL,
    SignInDependencies,
    build_sign_in_command,
)
from auth_sandbox.sign_in_session import SIGN_IN_COMMAND_NAME, SandboxSession
from auth_sandbox.template_config import render_template_config

_runtime_dir_option = click.option(
    "--runtime-dir",
    type=click.Path(path_type=Path),
    default=RUNTIME_DIR,
    show_default=True,
    help="The sandbox's tmpfs: the session's key and settings, the two token digests and the latchkey directory.",
)


def _apply_sign_in_environment(environment: Mapping[str, str]) -> None:
    """Put the sign-in environment into this process, which every ``latchkey`` child inherits.

    A deliberate exception to never mutating ``os.environ``: the desktop's ``Latchkey`` wrapper builds every
    child's environment from ``os.environ`` and takes none of its own, and this process is a one-shot program.
    """
    os.environ.pop(LATCHKEY_GATEWAY_ENV_VAR, None)
    os.environ.update(environment)


def _build_sign_in_dependencies(
    paths: SandboxPaths, latchkey_binary: str, environment: Mapping[str, str]
) -> SignInDependencies:
    """The desktop's wrapper over the sandbox's directory, with the session's key and fingerprint in the
    environment.

    The binary is only looked up, not run: the wrapper would let a missing one escape its flows as a process
    error rather than a ``LatchkeyError``, and the image build has already checked its version.
    """
    latchkey_executable = shutil.which(latchkey_binary)
    if latchkey_executable is None:
        raise MissingMaterialError(f"no latchkey at {latchkey_binary}")
    _apply_sign_in_environment(environment)
    return SignInDependencies(
        latchkey=LatchkeyAdapter(
            latchkey=Latchkey(
                latchkey_binary=latchkey_binary,
                latchkey_directory=paths.latchkey_directory,
            ),
            screen_browser=LatchkeyScreenBrowser(
                latchkey_executable=Path(latchkey_executable),
                latchkey_directory=paths.latchkey_directory,
                environment=environment,
            ),
        ),
        runner=SubprocessLatchkeyRunner(),
        environment=environment,
        clock=SystemClock(),
    )


sign_in_command = build_sign_in_command(_build_sign_in_dependencies)


@click.command()
@click.option(
    "--host",
    default=SERVICE_LOOPBACK_HOST,
    show_default=True,
    help="The address to serve on (a sandbox binds every interface; every route but the health one needs the token).",
)
@click.option(
    "--port",
    type=int,
    default=SERVICE_PORT,
    show_default=True,
    help="The port to serve on.",
)
@click.option(
    "--sign-in-program",
    type=click.Path(path_type=Path),
    default=INSTALL_DIR / VENV_DIRNAME / "bin" / SIGN_IN_COMMAND_NAME,
    show_default=True,
    help="The sign-in program the service starts for each sign-in.",
)
@click.option(
    "--screen-health-url",
    default=f"{SCREEN_SERVICE_URL}{HEALTH_ROUTE}",
    show_default=True,
    help="The Screen's health route, which the service's own health route answers with.",
)
@_runtime_dir_option
def service_command(
    host: str,
    port: int,
    sign_in_program: Path,
    screen_health_url: str,
    runtime_dir: Path,
) -> None:
    """Serve the sandbox's routes: the session, the sign-in and its result (run by the sandbox's supervisord)."""
    logger.remove()
    logger.add(sys.stderr, level="INFO")
    paths = SandboxPaths(runtime_dir=runtime_dir)
    try:
        chrome_origin = chrome_origin_from_environ(os.environ)
    except ServiceConfigurationError as e:
        raise click.ClickException(str(e)) from e
    session = SandboxSession(
        paths=paths,
        sign_in_command=(str(sign_in_program),),
        base_environment=dict(os.environ),
    )
    app = build_app(
        session,
        ServiceSettings(
            control_token_sha256_path=paths.control_token_sha256_path,
            chrome_origin=chrome_origin,
        ),
        HttpScreenProbe(health_url=screen_health_url),
    )
    with serve_in_background(host, port, app):
        try:
            exit_code = wait_for_shutdown_signal()
        finally:
            session.shut_down()
    sys.exit(exit_code)


@click.command()
@click.option(
    "--claim-file",
    type=click.Path(path_type=Path),
    default=CLAIM_PATH,
    show_default=True,
    help="The claim the connector writes.",
)
@_runtime_dir_option
def await_claim_command(claim_file: Path, runtime_dir: Path) -> None:
    """Wait for the connector's claim, admit the user it names, and return when their claim ends (the boot script
    then ends the sandbox)."""
    logger.remove()
    logger.add(sys.stderr, level="INFO")
    sandbox_paths = SandboxPaths(runtime_dir=runtime_dir)
    paths = ClaimPaths(
        claim_path=claim_file,
        control_token_sha256_path=sandbox_paths.control_token_sha256_path,
        screen_token_sha256_path=sandbox_paths.screen_token_sha256_path,
    )
    try:
        serve_claim(paths, SystemClock(), CLAIM_POLL_INTERVAL_SECONDS)
    except OSError as e:
        click.echo(str(e), err=True)
        sys.exit(EXIT_MISSING_MATERIAL)


@click.command()
@click.argument("output", type=click.Path(path_type=Path))
@click.option(
    "--browser-executable",
    type=click.Path(path_type=Path),
    default=SIGN_IN_BROWSER_PATH,
    show_default=True,
    help="The browser latchkey launches for a sign-in.",
)
def render_config_command(output: Path, browser_executable: Path) -> None:
    """Write the template config.json the image carries (run at image build, not in a live sandbox)."""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        render_template_config(browser_executable, datetime.now(timezone.utc))
    )


install_plugins_command = build_install_plugins_command(
    KNOWN_SERVICE_PLUGINS, fetch_plugin_archive
)
