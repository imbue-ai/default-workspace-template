"""Helpers for the tests: a claimed sandbox and its service's callers, a plan for the stand-in sign-in program, and,
for the tests that run a real ``latchkey``, fabricated stores and browser states."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl

import psutil
from flask import Flask
from flask.testing import FlaskClient
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_latchkey.core import BROWSER_STATE_FILENAME
from pydantic import Field, SecretStr

from auth_sandbox.callback import OAUTH_CALLBACK_PATH
from auth_sandbox.errors import LatchkeyCommandError
from auth_sandbox.image_build import XDG_OPEN_SHIM_SOURCE
from auth_sandbox.interfaces import ScreenProbeInterface
from auth_sandbox.mock_sign_in_program_test import (
    FakeSignInPlan,
    FakeSignInRecord,
    read_record,
)
from auth_sandbox.runtime_files import SandboxPaths, write_private_file
from auth_sandbox.service import ServiceSettings, build_app
from auth_sandbox.sign_in_session import SandboxSession, SignInState

CHROME_ORIGIN: Final[str] = "https://studio.example.com"
CONTROL_TOKEN: Final[str] = "control-token-AbCdEf0123456789_-AbCdEf0123456789xyz"
LATCHKEY_KEY: Final[str] = base64.b64encode(bytes(range(32))).decode("ascii")
# What a tier's deploy computes for its sandboxes: here an address alone, as a tier with a fixed origin has.
CALLBACK_PAYLOAD: Final[str] = (
    base64.urlsafe_b64encode(f"{CHROME_ORIGIN}/web/sign-in-callback".encode("ascii"))
    .decode("ascii")
    .rstrip("=")
)
# The directory of the stand-in for ``xdg-open`` as this library ships it, which the image installs elsewhere.
SHIMS_SOURCE_DIR: Final[Path] = (
    Path(__file__).resolve().parents[5] / XDG_OPEN_SHIM_SOURCE
).parent
# The real sign-in program, as a session starts it.
REAL_SIGN_IN_COMMAND: Final[tuple[str, ...]] = (
    sys.executable,
    "-c",
    "from auth_sandbox.cli import sign_in_command; sign_in_command()",
)
# Latchkey's description of a service that offers a browser sign-in, and its listing of a store that holds one
# account of it beside another service's unnamed default.
SLACK_SERVICE_INFO: Final[dict[str, object]] = {
    "type": "built-in",
    "authOptions": ["browser", "set"],
    "credentials": {},
}
SLACK_LISTING: Final[dict[str, object]] = {
    "slack": {"me@example.com": {"credentialType": "browser"}},
    "linear": {"": {"credentialType": "rawCurl"}},
}
# How long a test waits on a sign-in program, which is a Python process that has to start first.
SIGN_IN_WAIT_SECONDS: Final[float] = 30.0
_POLL_SECONDS: Final[float] = 0.02


class FakeSignInFiles(FrozenModel):
    """Where a test and the stand-in sign-in program meet."""

    plan_path: Path = Field(description="The plan the program follows")
    record_path: Path = Field(
        description="What the program was asked, once its browser is open"
    )
    release_path: Path = Field(
        description="The file whose appearance closes the browser"
    )

    def plan(self, plan: FakeSignInPlan) -> None:
        """Give the next sign-in its plan, and forget what the last one recorded."""
        self.record_path.unlink(missing_ok=True)
        self.release_path.unlink(missing_ok=True)
        self.plan_path.write_text(plan.model_dump_json())

    def wait_for_the_browser(self) -> FakeSignInRecord:
        """Wait until the sign-in's browser is open, and answer what the program was asked up to then."""
        wait_for(
            lambda: read_record(self.record_path) is not None,
            timeout=SIGN_IN_WAIT_SECONDS,
            poll_interval=_POLL_SECONDS,
            error_message="the sign-in program never opened its browser",
        )
        record = read_record(self.record_path)
        assert record is not None
        return record

    def close_the_browser(self) -> None:
        self.release_path.write_text("")


def claim(paths: SandboxPaths, control_token: str) -> None:
    """Install the control token's digest, as the claim watcher does."""
    digest = hashlib.sha256(control_token.encode("utf-8")).hexdigest()
    write_private_file(paths.control_token_sha256_path, (digest + "\n").encode("ascii"))


def build_service_app(
    session: SandboxSession,
    paths: SandboxPaths,
    screen_probe: ScreenProbeInterface,
    callback_payload: str | None = None,
) -> Flask:
    """The sandbox's service over ``session``, admitting whoever ``claim`` installs; with a ``callback_payload``,
    the service of a sandbox that was created with one."""
    return build_app(
        session,
        ServiceSettings(
            control_token_sha256_path=paths.control_token_sha256_path,
            chrome_origin=CHROME_ORIGIN,
            callback_payload=callback_payload,
        ),
        screen_probe,
    )


def authorization_state(port: int | str) -> str:
    """The ``state`` of an authorization request as latchkey builds one for a sign-in in the owner's own browser:
    the port its loopback server waits on is the last part, after the payload."""
    return f"7f3a9c1e-state.{CALLBACK_PAYLOAD}.{port}"


def authorization_url_for(port: int | str) -> str:
    """The address latchkey opens for such a sign-in, with ``authorization_state(port)`` as its ``state``."""
    return (
        "https://accounts.example.com/o/oauth2/auth?client_id=client&redirect_uri="
        f"https%3A%2F%2Fimbue-ai.github.io%2Foauth-callback%2F&state={authorization_state(port)}"
    )


@contextmanager
def latchkey_loopback(
    received: list[list[tuple[str, str]]], status: int = 200
) -> Generator[int, None, None]:
    """What stands for latchkey's loopback server, at the port the block is given: it records each callback's
    query, answers ``status``, and logs nothing, so that what a test finds in the logs is the service's own."""

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path, _, query = self.path.partition("?")
            is_callback = path == OAUTH_CALLBACK_PATH
            if is_callback:
                received.append(parse_qsl(query, keep_blank_values=True))
            self.send_response(status if is_callback else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), CallbackHandler)
    thread = threading.Thread(
        target=server.serve_forever, name="fake-latchkey-loopback", daemon=True
    )
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def session_body(**overrides: object) -> dict[str, object]:
    """A session with no browser state and no fingerprint settings, unless overridden."""
    body: dict[str, object] = {
        "latchkey_key": LATCHKEY_KEY,
        "browser_state": None,
        "fingerprint_seed": None,
        "timezone": None,
    }
    body.update(overrides)
    return body


def sign_in_body(**overrides: object) -> dict[str, object]:
    """A sign-in to slack with the account the browser names, unless overridden."""
    body: dict[str, object] = {
        "service": "slack",
        "account": None,
        "is_new_account": False,
        "registration": None,
    }
    body.update(overrides)
    return body


def wait_for_sign_in_to_end(session: SandboxSession) -> SignInState:
    """Wait until the sign-in is no longer running, and answer where it stands."""
    wait_for(
        lambda: session.sign_in_status().state != SignInState.RUNNING,
        timeout=SIGN_IN_WAIT_SECONDS,
        poll_interval=_POLL_SECONDS,
        error_message="the sign-in never ended",
    )
    return session.sign_in_status().state


def is_process_gone(pid: int) -> bool:
    """Whether no live process has the pid (one that ended and awaits its parent's wait is gone)."""
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def put_session(client: FlaskClient, **overrides: object) -> None:
    response = client.put(
        "/session", json=session_body(**overrides), headers=bearer(CONTROL_TOKEN)
    )
    assert response.status_code == 200, response.get_data(as_text=True)


# Each program takes its arguments after the module path, whatever node put ahead of them in ``argv``.
_FABRICATE_STATE_PROGRAM = """
const args = process.argv.slice(process.argv.findIndex((arg) => arg.endsWith("encryptedStorage.js")));
const { EncryptedStorage } = await import(args[0]);
new EncryptedStorage(args[1]).writeFile(args[2], args[3]);
"""
_READ_STATE_PROGRAM = """
const args = process.argv.slice(process.argv.findIndex((arg) => arg.endsWith("encryptedStorage.js")));
const { EncryptedStorage } = await import(args[0]);
process.stdout.write(new EncryptedStorage(args[1]).readFile(args[2]));
"""


def latchkey_on_path() -> str | None:
    """The ``latchkey`` the environment offers, or None when there is none to test against."""
    return shutil.which("latchkey")


def _encrypted_storage_module(latchkey_binary: str) -> Path:
    """The CLI's own ``EncryptedStorage`` module, found from the binary's real location."""
    resolved = Path(os.path.realpath(latchkey_binary))
    for parent in resolved.parents:
        if parent.name == "latchkey" and (parent / "package.json").is_file():
            module = parent / "dist" / "src" / "encryptedStorage.js"
            if module.is_file():
                return module
    raise LatchkeyCommandError(
        f"could not find latchkey's package beside {latchkey_binary}"
    )


def _run_node(program: str, arguments: list[str]) -> str:
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", program, "--", *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if completed.returncode != 0:
        raise LatchkeyCommandError(
            f"node exited {completed.returncode}: {completed.stderr.strip()}"
        )
    return completed.stdout


def fabricate_browser_state(
    latchkey_binary: str, directory: Path, key: SecretStr, state: dict[str, object]
) -> Path:
    """Write ``state`` as ``browser_state.json.enc`` under ``key``, exactly as a completed sign-in would."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / BROWSER_STATE_FILENAME
    _run_node(
        _FABRICATE_STATE_PROGRAM,
        [
            str(_encrypted_storage_module(latchkey_binary)),
            key.get_secret_value(),
            str(path),
            json.dumps(state),
        ],
    )
    return path


def read_browser_state(
    latchkey_binary: str, path: Path, key: SecretStr
) -> dict[str, object]:
    """Decrypt a browser state file with ``key`` through the CLI's own storage module."""
    text = _run_node(
        _READ_STATE_PROGRAM,
        [
            str(_encrypted_storage_module(latchkey_binary)),
            key.get_secret_value(),
            str(path),
        ],
    )
    return json.loads(text)


def _run_latchkey(
    latchkey_binary: str,
    arguments: list[str],
    directory: Path,
    key: SecretStr,
    what: str,
) -> str:
    """Run the CLI against the store in ``directory`` under ``key`` and answer its stdout.

    Raises:
        LatchkeyCommandError: on a non-zero exit, naming ``what`` (the subcommand) and its stderr.
    """
    completed = subprocess.run(
        [latchkey_binary, *arguments],
        env={
            **os.environ,
            "LATCHKEY_DIRECTORY": str(directory),
            "LATCHKEY_ENCRYPTION_KEY": key.get_secret_value(),
            "LATCHKEY_DISABLE_COUNTING": "1",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if completed.returncode != 0:
        raise LatchkeyCommandError(
            f"latchkey {what} exited {completed.returncode}: {completed.stderr.strip()}"
        )
    return completed.stdout


def store_credential(
    latchkey_binary: str,
    directory: Path,
    key: SecretStr,
    service: str,
    account: str | None,
) -> None:
    """``latchkey auth set`` a raw header credential into ``directory`` under ``key``, as the harness does."""
    arguments: list[str] = []
    if account is not None:
        arguments.extend(["--account", account])
    arguments.extend(
        ["auth", "set", service, "-H", f"Authorization: Bearer {service}-token"]
    )
    _run_latchkey(latchkey_binary, arguments, directory, key, "auth set")


def list_accounts(
    latchkey_binary: str, directory: Path, key: SecretStr
) -> dict[str, list[str]]:
    """The accounts per service a store holds, read with ``latchkey auth list`` under ``key``."""
    listed = json.loads(
        _run_latchkey(latchkey_binary, ["auth", "list"], directory, key, "auth list")
    )
    return {service: sorted(accounts) for service, accounts in listed.items()}
