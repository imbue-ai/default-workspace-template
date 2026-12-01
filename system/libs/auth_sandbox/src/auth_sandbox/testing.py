"""Helpers for the tests: a claimed sandbox and its service's callers, a plan for the stand-in sign-in program, and,
for the tests that run a real ``latchkey``, fabricated stores and browser states."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final

import psutil
from flask import Flask
from flask.testing import FlaskClient
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_latchkey.core import BROWSER_STATE_FILENAME
from pydantic import Field, SecretStr

from auth_sandbox.errors import LatchkeyCommandError
from auth_sandbox.interfaces import ScreenProbeInterface
from auth_sandbox.mock_sign_in_program_test import (
    FakeInstallationWaitRecord,
    FakeSignInPlan,
    FakeSignInRecord,
    read_installation_wait_record,
    read_record,
)
from auth_sandbox.runtime_files import SandboxPaths, write_private_file
from auth_sandbox.service import ServiceSettings, build_app
from auth_sandbox.sign_in_session import SandboxSession, SignInState

CHROME_ORIGIN: Final[str] = "https://studio.example.com"
CONTROL_TOKEN: Final[str] = "control-token-AbCdEf0123456789_-AbCdEf0123456789xyz"
LATCHKEY_KEY: Final[str] = base64.b64encode(bytes(range(32))).decode("ascii")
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
# Latchkey's listing of a store that holds one GitHub account, signed in to by authorizing the GitHub app.
GITHUB_APP_LISTING: Final[dict[str, object]] = {
    "github": {"octocat": {"credentialType": "oauth", "credentialStatus": "unknown"}}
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
    installation_record_path: Path = Field(
        description="What a wait for the GitHub app was asked, once the program waits"
    )
    installation_release_path: Path = Field(
        description="The file whose appearance ends a wait for the GitHub app"
    )

    def plan(self, plan: FakeSignInPlan) -> None:
        """Give the next sign-in its plan, and forget what the last one recorded."""
        for left_behind in (
            self.record_path,
            self.release_path,
            self.installation_record_path,
            self.installation_release_path,
        ):
            left_behind.unlink(missing_ok=True)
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

    def wait_for_the_installation_wait(self) -> FakeInstallationWaitRecord:
        """Wait until the sign-in waits for the GitHub app, and answer what that wait was asked."""
        wait_for(
            lambda: read_installation_wait_record(self.installation_record_path)
            is not None,
            timeout=SIGN_IN_WAIT_SECONDS,
            poll_interval=_POLL_SECONDS,
            error_message="the sign-in program never waited for the GitHub app",
        )
        record = read_installation_wait_record(self.installation_record_path)
        assert record is not None
        return record

    def end_the_installation_wait(self) -> None:
        self.installation_release_path.write_text("")


def claim(paths: SandboxPaths, control_token: str) -> None:
    """Install the control token's digest, as the claim watcher does."""
    digest = hashlib.sha256(control_token.encode("utf-8")).hexdigest()
    write_private_file(paths.control_token_sha256_path, (digest + "\n").encode("ascii"))


def build_service_app(
    session: SandboxSession, paths: SandboxPaths, screen_probe: ScreenProbeInterface
) -> Flask:
    """The sandbox's service over ``session``, admitting whoever ``claim`` installs."""
    return build_app(
        session,
        ServiceSettings(
            control_token_sha256_path=paths.control_token_sha256_path,
            chrome_origin=CHROME_ORIGIN,
        ),
        screen_probe,
    )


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


# What stands in for the two latchkey modules ``open_screen_page.mjs`` loads: a browser that appends what it was
# asked to a file, one JSON object a line, in place of launching one.
_FAKE_PLAYWRIGHT_UTILS_MODULE = """
import { appendFileSync } from "node:fs";

const RECORD_PATH = %s;
const IS_WINDOW_CLOSED_AT_ONCE = %s;
const IS_PAGE_LOADED = %s;
const record = (entry) => appendFileSync(RECORD_PATH, JSON.stringify(entry) + "\\n");

export async function withTempBrowserContext(encryptedStorage, options, callback) {
  record({
    event: "launched",
    pid: process.pid,
    key: encryptedStorage.key,
    options,
    display: process.env.DISPLAY ?? null,
  });
  const listeners = {};
  const page = {
    on: (name, listener) => {
      listeners[name] = listener;
    },
    goto: async (url, gotoOptions) => {
      record({ event: "shown", url, options: gotoOptions });
      if (IS_WINDOW_CLOSED_AT_ONCE) {
        setTimeout(() => listeners.close(), 0);
      }
      if (!IS_PAGE_LOADED) {
        throw new Error("page.goto: Timeout 30000ms exceeded.");
      }
    },
  };
  const result = await callback({ browser: { on: () => {} }, context: { newPage: async () => page } });
  record({ event: "state written back" });
  return result;
}
"""
_FAKE_ENCRYPTED_STORAGE_MODULE = """
export class EncryptedStorage {
  constructor(key) {
    this.key = key;
  }
}
"""


def write_fake_latchkey_browser_modules(
    directory: Path,
    record_path: Path,
    is_window_closed_at_once: bool = False,
    is_page_loaded: bool = True,
) -> None:
    """Put stand-ins for latchkey's browser modules in ``directory``, where a ``latchkey`` executable there has
    ``open_screen_page.mjs`` look for them: nothing is launched, and what would have been is recorded."""
    (directory / "playwrightUtils.js").write_text(
        _FAKE_PLAYWRIGHT_UTILS_MODULE
        % (
            json.dumps(str(record_path)),
            json.dumps(is_window_closed_at_once),
            json.dumps(is_page_loaded),
        )
    )
    (directory / "encryptedStorage.js").write_text(_FAKE_ENCRYPTED_STORAGE_MODULE)


def read_screen_page_record(record_path: Path) -> list[dict[str, object]]:
    """What the stand-in browser modules were asked so far, in order."""
    try:
        return [json.loads(line) for line in record_path.read_text().splitlines()]
    except FileNotFoundError:
        return []


def wait_for_a_shown_page(record_path: Path) -> list[dict[str, object]]:
    """Wait until the stand-in browser has been sent to a page, and answer what it was asked up to then."""
    wait_for(
        lambda: any(
            entry["event"] == "shown" for entry in read_screen_page_record(record_path)
        ),
        timeout=SIGN_IN_WAIT_SECONDS,
        poll_interval=_POLL_SECONDS,
        error_message="no page was ever shown",
    )
    return read_screen_page_record(record_path)


def node_on_path() -> str | None:
    """The ``node`` the environment offers, or None when there is none to run a script with."""
    return shutil.which("node")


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
