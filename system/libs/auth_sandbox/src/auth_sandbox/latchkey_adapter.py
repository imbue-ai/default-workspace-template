"""The real implementations: ``imbue.mngr_latchkey`` behind the sign-in interface, a subprocess behind the latchkey
runner, and the machine's clock."""

import signal
import subprocess
import threading
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import closing, contextmanager
from typing import Final

import httpx2
from imbue.concurrency_group.event_utils import ShutdownEvent
from imbue.mngr_latchkey.catalog_registrations import (
    hold_mcp_sign_in_to_what_its_server_publishes,
    registered_service_entry_from_catalog_registration,
)
from imbue.mngr_latchkey.core import (
    Latchkey,
    LatchkeyError,
    write_custom_service_registration,
)
from imbue.mngr_latchkey.custom_services import (
    CustomServiceError,
    is_mcp_login_registration,
)
from imbue.mngr_latchkey.github_app import (
    GithubAppInstallationOutcome,
    GithubAppInstallationWait,
    wait_for_github_app_installation,
)
from imbue.mngr_latchkey.mcp_metadata import FetchJson
from loguru import logger
from pydantic import Field, JsonValue

from auth_sandbox.errors import (
    LatchkeyCommandError,
    MissingMaterialError,
    RegistrationRefusedError,
)
from auth_sandbox.interfaces import (
    ClockInterface,
    FinishedCommand,
    LatchkeyRunnerInterface,
    ScreenBrowserInterface,
    SignInLatchkeyInterface,
)
from auth_sandbox.template_config import merge_minds_config

# The queries read a local store offline; the desktop budgets a few seconds for one and this is generous.
_QUERY_TIMEOUT_SECONDS: Final[float] = 60.0
# How long one well-known document may take, as on the desktop. Two or three are read for one registration.
_WELL_KNOWN_TIMEOUT_SECONDS: Final[float] = 5.0
# How long to leave between two reads of a GitHub account's app installations, as on the desktop.
GITHUB_APP_INSTALLATION_POLL_SECONDS: Final[float] = 3.0


def fetch_well_known_json(url: str) -> JsonValue:
    """Read a well-known metadata document, or None if there is none to read, as the desktop reads one: redirects
    followed, and anything but a JSON body with a 200 behind it is no document."""
    try:
        response = httpx2.get(
            url,
            timeout=_WELL_KNOWN_TIMEOUT_SECONDS,
            headers={"Accept": "application/json"},
            follow_redirects=True,
        )
    except httpx2.HTTPError as e:
        logger.info("Could not read {}: {}", url, e)
        return None
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        logger.info("{} did not return JSON", url)
        return None


@contextmanager
def _set_by_sigterm(shutdown_event: ShutdownEvent) -> Generator[None, None, None]:
    """Have a SIGTERM set the event instead of ending the process, for the block.

    The service ends a sign-in by sending its program a SIGTERM and killing what is left a few seconds later. A wait
    that ends on the signal leaves the program those seconds to undo what the sign-in stored.
    """
    previous_handler = signal.signal(
        signal.SIGTERM, lambda _signal_number, _frame: shutdown_event.set()
    )
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous_handler)


class LatchkeyAdapter(SignInLatchkeyInterface):
    """The desktop's ``Latchkey`` wrapper, pointed at the sandbox's directory.

    The wrapper reads the encryption key through ``LATCHKEY_ENCRYPTION_KEY`` in the process environment (its
    operator override), which the sign-in program sets from the sandbox's key file before building this.
    ``initialize`` is the wrapper's config merge without its ``latchkey --version`` run (``template_config``).
    """

    latchkey: Latchkey = Field(
        frozen=True,
        description="The wrapper, built with the sandbox's directory and binary",
    )
    screen_browser: ScreenBrowserInterface = Field(
        frozen=True,
        description="What shows a page on the Screen once latchkey's own browser has closed",
    )
    fetch_json: FetchJson = Field(
        default=fetch_well_known_json,
        frozen=True,
        description="What reads the documents an MCP server publishes its sign-in in",
    )
    installation_poll_interval_seconds: float = Field(
        default=GITHUB_APP_INSTALLATION_POLL_SECONDS,
        frozen=True,
        description="How long to leave between two reads of a GitHub account's app installations",
    )

    def initialize(self) -> None:
        merge_minds_config(self.latchkey.latchkey_directory)

    def register_service(
        self, service_name: str, registration: Mapping[str, JsonValue]
    ) -> None:
        try:
            entry = registered_service_entry_from_catalog_registration(
                service_name, registration
            )
            if is_mcp_login_registration(entry):
                hold_mcp_sign_in_to_what_its_server_publishes(entry, self.fetch_json)
        except CustomServiceError as e:
            raise RegistrationRefusedError(
                f"The machine's registration of {service_name} is refused: {e}"
            ) from e
        try:
            write_custom_service_registration(
                self.latchkey.latchkey_directory, service_name, entry
            )
        except LatchkeyError as e:
            raise RegistrationRefusedError(str(e)) from e

    def auth_browser(self, service_name: str, account: str | None) -> tuple[bool, str]:
        return self.latchkey.auth_browser(service_name, account=account)

    def wait_for_github_app_installation(
        self, account: str, timeout_seconds: float
    ) -> GithubAppInstallationOutcome:
        shutdown_event = ShutdownEvent.build_root()
        wait = GithubAppInstallationWait(
            open_url_in_browser=self.screen_browser.open_page,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=self.installation_poll_interval_seconds,
        )
        with _set_by_sigterm(shutdown_event), closing(self.screen_browser):
            return wait_for_github_app_installation(
                self.latchkey, account, shutdown_event, wait
            )

    def clear_account(self, service_name: str, account: str) -> tuple[bool, str]:
        return self.latchkey.auth_clear(service_name, account=account)


class SubprocessLatchkeyRunner(LatchkeyRunnerInterface):
    """Runs the CLI as a child process: a binary that cannot start is a missing material, and a child that outlives
    its budget is a command error."""

    def run(
        self, argv: Sequence[str], environment: Mapping[str, str]
    ) -> FinishedCommand:
        try:
            completed = subprocess.run(
                list(argv),
                env=dict(environment),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=_QUERY_TIMEOUT_SECONDS,
                check=False,
            )
        except OSError as e:
            raise MissingMaterialError(f"could not run {argv[0]}: {e}") from e
        except subprocess.TimeoutExpired as e:
            raise LatchkeyCommandError(f"{argv[0]} did not finish: {e}") from e
        return FinishedCommand(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )


class SystemClock(ClockInterface):
    """The machine's clock; a pause is an uncontested wait on an event nobody sets."""

    def now(self) -> float:
        return time.time()

    def pause(self, seconds: float) -> None:
        threading.Event().wait(seconds)
