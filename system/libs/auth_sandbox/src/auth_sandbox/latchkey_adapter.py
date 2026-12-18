"""The real implementations: ``imbue.mngr_latchkey`` behind the sign-in interface, a subprocess behind the latchkey
runner, xdotool behind the browser's window, and the machine's clock."""

import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Final

import httpx2
from imbue.mngr_latchkey.catalog_registrations import (
    hold_mcp_sign_in_to_what_its_server_publishes,
    registered_service_entry_from_catalog_registration,
)
from imbue.mngr_latchkey.core import (
    Latchkey,
    LatchkeyError,
    SignInMethod,
    write_custom_service_registration,
)
from imbue.mngr_latchkey.custom_services import (
    CustomServiceError,
    is_mcp_login_registration,
)
from imbue.mngr_latchkey.mcp_metadata import FetchJson
from loguru import logger
from pydantic import Field, JsonValue

from auth_sandbox.errors import (
    BrowserWindowError,
    LatchkeyCommandError,
    MissingMaterialError,
    RegistrationRefusedError,
)
from auth_sandbox.interfaces import (
    BrowserWindowInterface,
    ClockInterface,
    FinishedCommand,
    LatchkeyRunnerInterface,
    SignInLatchkeyInterface,
)
from auth_sandbox.template_config import merge_minds_config

# The queries read a local store offline; the desktop budgets a few seconds for one and this is generous.
_QUERY_TIMEOUT_SECONDS: Final[float] = 60.0
# xdotool answers at once or not at all (a display that is not there).
_DISPLAY_TOOL_TIMEOUT_SECONDS: Final[float] = 10.0
# The sign-in browser's window class: Fortress, a Chromium.
_BROWSER_WINDOW_CLASS_PATTERN: Final[str] = "chrom|tilion"
# What moves Chromium's focus from its omnibox into the page (``page_focus``).
_FOCUS_PAGE_KEY: Final[str] = "shift+F6"
# How long one well-known document may take, as on the desktop. Two or three are read for one registration.
_WELL_KNOWN_TIMEOUT_SECONDS: Final[float] = 5.0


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
    fetch_json: FetchJson = Field(
        default=fetch_well_known_json,
        frozen=True,
        description="What reads the documents an MCP server publishes its sign-in in",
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

    def auth_browser_by_method(
        self, service_name: str, method: SignInMethod
    ) -> tuple[bool, str]:
        # The browser latchkey controls is the one the Screen streams. A new account's sign-in has had the
        # session's browser state removed already, so it is not asked to start empty a second way.
        return self.latchkey.auth_browser_by_method(
            service_name, method, is_ephemeral=False, is_system_browser=False
        )

    def auth_browser_in_own_browser(
        self, service_name: str, state_payload: str, account: str | None
    ) -> tuple[bool, str]:
        return self.latchkey.auth_browser_in_own_browser(
            service_name, state_payload=state_payload, account=account
        )


def _run_to_completion(
    argv: Sequence[str], environment: Mapping[str, str], timeout_seconds: float
) -> FinishedCommand:
    """Run ``argv`` to completion with no stdin, its output captured.

    Raises:
        OSError: when the program cannot be started.
        subprocess.TimeoutExpired: when it outlives ``timeout_seconds``.
    """
    completed = subprocess.run(
        list(argv),
        env=dict(environment),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    return FinishedCommand(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


class SubprocessLatchkeyRunner(LatchkeyRunnerInterface):
    """Runs the CLI as a child process: a binary that cannot start is a missing material, and a child that outlives
    its budget is a command error."""

    def run(
        self, argv: Sequence[str], environment: Mapping[str, str]
    ) -> FinishedCommand:
        try:
            return _run_to_completion(argv, environment, _QUERY_TIMEOUT_SECONDS)
        except OSError as e:
            raise MissingMaterialError(f"could not run {argv[0]}: {e}") from e
        except subprocess.TimeoutExpired as e:
            raise LatchkeyCommandError(f"{argv[0]} did not finish: {e}") from e


class XdotoolBrowserWindow(BrowserWindowInterface):
    """The browser's window as xdotool sees it on the sign-in's display: looked for by its class, and sent the key
    that moves the keyboard into the page (XTEST, to the window that has the keyboard, as the Screen's viewer sends
    keys)."""

    environment: Mapping[str, str] = Field(
        frozen=True, description="The sign-in's environment, which names the display"
    )

    def is_shown(self) -> bool:
        # A search that finds nothing exits 1 with nothing printed; any other failure is the display's.
        finished = self._run(
            [
                "xdotool",
                "search",
                "--onlyvisible",
                "--class",
                _BROWSER_WINDOW_CLASS_PATTERN,
            ]
        )
        if finished.returncode == 0:
            return finished.stdout.strip() != ""
        if finished.returncode == 1 and finished.stderr.strip() == "":
            return False
        raise BrowserWindowError(
            f"xdotool search failed ({finished.returncode}): {finished.stderr.strip()}"
        )

    def move_keyboard_into_page(self) -> None:
        finished = self._run(["xdotool", "key", _FOCUS_PAGE_KEY])
        if finished.returncode != 0:
            raise BrowserWindowError(
                f"xdotool key failed ({finished.returncode}): {finished.stderr.strip()}"
            )

    def _run(self, argv: Sequence[str]) -> FinishedCommand:
        try:
            return _run_to_completion(
                argv, self.environment, _DISPLAY_TOOL_TIMEOUT_SECONDS
            )
        except OSError as e:
            raise BrowserWindowError(f"could not run {argv[0]}: {e}") from e
        except subprocess.TimeoutExpired as e:
            raise BrowserWindowError(f"{argv[0]} did not finish: {e}") from e


class SystemClock(ClockInterface):
    """The machine's clock; a pause is an uncontested wait on an event nobody sets."""

    def now(self) -> float:
        return time.time()

    def pause(self, seconds: float) -> None:
        threading.Event().wait(seconds)
