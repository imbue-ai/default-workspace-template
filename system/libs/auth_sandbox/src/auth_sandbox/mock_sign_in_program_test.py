"""The sign-in program over the fake latchkey, for the tests that need a sign-in to run as a real process: the same
arguments, outcome file and exit codes as ``auth-sandbox-sign-in``, with a plan (a file an environment variable
names) in place of latchkey and the browser.

Run as ``python -m auth_sandbox.mock_sign_in_program_test``.
"""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr_latchkey.github_app import GithubAppInstallationOutcome
from pydantic import Field, JsonValue

from auth_sandbox.interfaces import FinishedCommand
from auth_sandbox.latchkey_adapter import SystemClock
from auth_sandbox.mock_latchkey_test import FakeLatchkey, FakeLatchkeyRunner
from auth_sandbox.primitives import (
    TILION_COUNTRY_ENV_VAR,
    TILION_SEED_ENV_VAR,
    TILION_TZ_ENV_VAR,
)
from auth_sandbox.runtime_files import SandboxPaths, write_private_file
from auth_sandbox.sign_in_program import SignInDependencies, build_sign_in_command

PLAN_ENV_VAR: Final[str] = "AUTH_SANDBOX_FAKE_SIGN_IN_PLAN"
FAKE_SIGN_IN_COMMAND: Final[tuple[str, ...]] = (
    sys.executable,
    "-m",
    "auth_sandbox.mock_sign_in_program_test",
)
CRASH_EXIT_CODE: Final[int] = 7
_RELEASE_POLL_SECONDS: Final[float] = 0.01
_IDLE_PROGRAM: Final[str] = "import threading; threading.Event().wait()"


class FakeSignInPlan(FrozenModel):
    """What the stand-in for latchkey and the browser does in one sign-in."""

    record_path: Path = Field(
        description="Where the program writes what was asked of it, once the browser is open"
    )
    release_path: Path | None = Field(
        default=None,
        description="The browser stays open until this file exists; None closes it at once",
    )
    is_browser_process_started: bool = Field(
        default=False,
        description="Whether the browser is a process of its own, in a process group of its own as Playwright's is",
    )
    is_crashing: bool = Field(
        default=False,
        description="Whether the program dies while the browser is open, leaving no outcome",
    )
    is_stored: bool = Field(
        default=True, description="Whether the sign-in stores a credential"
    )
    detail: str = Field(default="", description="Latchkey's reason when it does not")
    registration_refusal: str | None = Field(
        default=None, description="Why the registration is refused, when it is"
    )
    services_info: dict[str, JsonValue] = Field(
        default_factory=dict, description="What latchkey says of the service"
    )
    listing: dict[str, JsonValue] = Field(
        default_factory=dict,
        description="What latchkey lists as the store's accounts once the sign-in is done",
    )
    store_files: dict[str, str] = Field(
        default_factory=dict,
        description="Files the sign-in leaves in the latchkey directory, by name",
    )
    installation_record_path: Path | None = Field(
        default=None,
        description="Where the program writes what a wait for the GitHub app was asked, once it waits",
    )
    installation_release_path: Path | None = Field(
        default=None,
        description="The wait for the GitHub app lasts until this file exists; None ends it at once",
    )
    installation_outcome: GithubAppInstallationOutcome = Field(
        default=GithubAppInstallationOutcome.INSTALLED,
        description="How the wait for the GitHub app ends",
    )


class FakeSignInRecord(FrozenModel):
    """What one sign-in asked of the stand-in, written while its browser was open."""

    program_pid: int = Field(description="The sign-in program's process")
    browser_pid: int | None = Field(description="The browser's process, if it has one")
    is_browser_state_present: bool = Field(
        description="Whether the store held a browser state when the browser opened"
    )
    initialized_count: int = Field(description="How many times the config was merged")
    registrations: list[tuple[str, dict[str, JsonValue]]] = Field(
        description="(service, registration) per registration"
    )
    browser_calls: list[tuple[str, str | None]] = Field(
        description="(service, account) per browser sign-in"
    )
    launcher_seed: str = Field(description="TILION_SEED of the sign-in's environment")
    launcher_timezone: str = Field(description="TILION_TZ of the sign-in's environment")
    launcher_country: str = Field(
        description="TILION_COUNTRY of the sign-in's environment"
    )


class FakeInstallationWaitRecord(FrozenModel):
    """What one wait for the GitHub app asked of the stand-in, written while it waited."""

    program_pid: int = Field(description="The sign-in program's process")
    account: str = Field(description="The account whose app is waited for")
    timeout_seconds: float = Field(description="How long the wait may last")


def read_record(path: Path) -> FakeSignInRecord | None:
    """The record a sign-in left, or None while its browser has not opened."""
    try:
        return FakeSignInRecord.model_validate_json(path.read_text())
    except FileNotFoundError:
        return None


def read_installation_wait_record(path: Path) -> FakeInstallationWaitRecord | None:
    """The record a wait for the GitHub app left, or None while no such wait has begun."""
    try:
        return FakeInstallationWaitRecord.model_validate_json(path.read_text())
    except FileNotFoundError:
        return None


def _build_fake_dependencies(
    paths: SandboxPaths, latchkey_binary: str, environment: Mapping[str, str]
) -> SignInDependencies:
    plan = FakeSignInPlan.model_validate_json(
        Path(os.environ[PLAN_ENV_VAR]).read_text()
    )
    latchkey = FakeLatchkey(
        is_sign_in_stored=plan.is_stored,
        sign_in_detail=plan.detail,
        registration_refusal=plan.registration_refusal,
        installation_outcome=plan.installation_outcome,
    )

    def stand_for_the_browser() -> None:
        browser = (
            subprocess.Popen(
                [sys.executable, "-c", _IDLE_PROGRAM], start_new_session=True
            )
            if plan.is_browser_process_started
            else None
        )
        record = FakeSignInRecord(
            program_pid=os.getpid(),
            browser_pid=None if browser is None else browser.pid,
            is_browser_state_present=paths.latchkey_browser_state_path.exists(),
            initialized_count=latchkey.initialized_count,
            registrations=latchkey.registrations,
            browser_calls=latchkey.browser_calls,
            launcher_seed=environment[TILION_SEED_ENV_VAR],
            launcher_timezone=environment[TILION_TZ_ENV_VAR],
            launcher_country=environment[TILION_COUNTRY_ENV_VAR],
        )
        write_private_file(plan.record_path, record.model_dump_json().encode("utf-8"))
        if plan.is_crashing:
            os._exit(CRASH_EXIT_CODE)
        while plan.release_path is not None and not plan.release_path.exists():
            threading.Event().wait(_RELEASE_POLL_SECONDS)
        if browser is not None:
            browser.kill()
            browser.wait()
        for name, content in plan.store_files.items():
            (paths.latchkey_directory / name).write_text(content)

    def stand_for_the_owner_at_the_apps_page() -> None:
        account, timeout_seconds = latchkey.installation_waits[-1]
        if plan.installation_record_path is not None:
            record = FakeInstallationWaitRecord(
                program_pid=os.getpid(),
                account=account,
                timeout_seconds=timeout_seconds,
            )
            write_private_file(
                plan.installation_record_path, record.model_dump_json().encode("utf-8")
            )
        while (
            plan.installation_release_path is not None
            and not plan.installation_release_path.exists()
        ):
            threading.Event().wait(_RELEASE_POLL_SECONDS)

    latchkey.on_auth_browser = stand_for_the_browser
    latchkey.on_installation_wait = stand_for_the_owner_at_the_apps_page
    runner = FakeLatchkeyRunner(
        answer_by_subcommand={
            "services info": FinishedCommand(
                returncode=0, stdout=json.dumps(plan.services_info), stderr=""
            ),
            "auth list": FinishedCommand(
                returncode=0, stdout=json.dumps(plan.listing), stderr=""
            ),
        }
    )
    return SignInDependencies(
        latchkey=latchkey, runner=runner, environment=environment, clock=SystemClock()
    )


fake_sign_in_command = build_sign_in_command(_build_fake_dependencies)

if __name__ == "__main__":
    fake_sign_in_command()
