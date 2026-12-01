"""A page on the Screen once a sign-in's own browser has closed, in that browser and with the session it left.

Latchkey closes its browser when a sign-in ends and has no command that opens a page. So a page is shown by a node
script, ``open_screen_page.mjs`` beside this module, which opens the browser the way latchkey's sign-ins do: the
executable the sandbox's latchkey config names (the sign-in browser script), launched through latchkey's Playwright,
with the cookies of the ``browser_state.json.enc`` the sign-in wrote. Whoever signed in is therefore still signed in
on the page. The script runs for as long as the page is shown and is ended with the browser it launched.
"""

import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from imbue.mngr_latchkey.core import BROWSER_STATE_FILENAME
from loguru import logger
from pydantic import Field, PrivateAttr

from auth_sandbox.interfaces import ScreenBrowserInterface
from auth_sandbox.process_tree import terminate_process_tree
from auth_sandbox.template_config import configured_browser_executable

OPEN_SCREEN_PAGE_SCRIPT: Final[Path] = Path(__file__).with_name("open_screen_page.mjs")
# Latchkey is a node program, so the node that runs it is on PATH wherever it is.
NODE_BINARY: Final[str] = "node"
CHECK_OPTION: Final[str] = "--check"
# How long the page's browser gets to close before what is left of it is killed.
_STOP_GRACE_SECONDS: Final[float] = 3.0


class LatchkeyScreenBrowser(ScreenBrowserInterface):
    """Shows a page in the browser latchkey drives, started with the session latchkey's last sign-in left."""

    latchkey_executable: Path = Field(
        frozen=True,
        description="The latchkey CLI, beside whose modules the script finds what opens a sign-in's browser",
    )
    latchkey_directory: Path = Field(
        frozen=True,
        description="The sandbox's latchkey directory: the config that names the browser, and the browser state",
    )
    environment: Mapping[str, str] = Field(
        frozen=True,
        description="The sign-in's environment: the Screen's display, the key and the browser's fingerprint",
    )
    stop_grace_seconds: float = Field(
        default=_STOP_GRACE_SECONDS,
        frozen=True,
        description="How long the browser gets to close",
    )

    _process: subprocess.Popen[bytes] | None = PrivateAttr(default=None)

    def open_page(self, url: str) -> bool:
        self.close()
        browser_executable = configured_browser_executable(self.latchkey_directory)
        if browser_executable is None:
            logger.error(
                "The latchkey config in {} names no browser to show {} in",
                self.latchkey_directory,
                url,
            )
            return False
        try:
            self._process = subprocess.Popen(
                [
                    NODE_BINARY,
                    str(OPEN_SCREEN_PAGE_SCRIPT),
                    str(self.latchkey_executable),
                    str(browser_executable),
                    str(self.latchkey_directory / BROWSER_STATE_FILENAME),
                    url,
                ],
                env=dict(self.environment),
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as e:
            logger.error("The browser for {} could not be started: {}", url, e)
            return False
        return True

    def close(self) -> None:
        process = self._process
        if process is None:
            return
        self._process = None
        returncode = process.poll()
        if returncode is None:
            terminate_process_tree(process, self.stop_grace_seconds)
        elif returncode != 0:
            logger.error("The browser a page was shown in exited {}", returncode)
        else:
            # The page's window was closed, which ends the script without an error.
            pass
